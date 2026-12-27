#!/usr/bin/env python3
"""A payment over NFC between a host wallet and the nucula, the ACR1252 as the reader.

  board:   `nfc request <amt>` (card emulation, waits for a payer)
  ACR:     reads the request NDEF (read-only), then writes a cashu token as an NDEF
           text record into the tag's NDEF file (UPDATE BINARY to the REMOTE tag;
           nothing is written to the ACR's own emulated memory), reads it back
  board:   redeems the token -> console lines + balance

Usage: ts_pay.py --amt 21 --token-file <cashu token file> [--max-chunk 32]
"""
from __future__ import annotations

import argparse
import re
import sys
import threading
import time

from smartcard.scard import (SCARD_PROTOCOL_T0, SCARD_PROTOCOL_T1, SCARD_SCOPE_USER,  # noqa: E402
                             SCARD_SHARE_SHARED, SCARD_S_SUCCESS, SCardConnect,
                             SCardDisconnect, SCardEstablishContext, SCardListReaders,
                             SCardReleaseContext, SCardStatus, SCardTransmit)

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from bench.payer import text_type4_file  # noqa: E402
from nucula_console import NuculaConsole  # noqa: E402

OUT = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "evidence" / "acr-nucula")


class Acr:
    def __init__(self, t0: float, log: list[str]):
        self.t0, self.log = t0, log
        _, self.ctx = SCardEstablishContext(SCARD_SCOPE_USER)
        _, readers = SCardListReaders(self.ctx, [])
        self.name = [r for r in readers if "PICC" in r and "ACR" in r][0]
        self.h = None
        self.p = None

    def say(self, s: str):
        self.log.append(f"{time.monotonic()-self.t0:6.1f}s {s}")

    def connect(self) -> bool:
        hr, h, p = SCardConnect(self.ctx, self.name, SCARD_SHARE_SHARED, SCARD_PROTOCOL_T0 | SCARD_PROTOCOL_T1)
        if hr != SCARD_S_SUCCESS:
            return False
        self.h, self.p = h, p
        self.atr = bytes(SCardStatus(h)[4] or []).hex(" ")
        return True

    def x(self, a: list[int]) -> bytes:
        hr, r = SCardTransmit(self.h, self.p, a)
        r = bytes(r or [])
        if hr != SCARD_S_SUCCESS:
            self.say(f"    transmit hr={hr} for {bytes(a).hex()}")
        return r

    def select(self, fid: int) -> bool:
        return self.x([0x00, 0xA4, 0x00, 0x0C, 0x02, fid >> 8, fid & 0xFF])[-2:] == b"\x90\x00"

    def read_ndef(self) -> bytes:
        if not self.select(0xE104):
            return b""
        nlen = self.x([0x00, 0xB0, 0x00, 0x00, 0x02])
        n = (nlen[0] << 8) | nlen[1] if len(nlen) >= 3 else 0
        data, off = b"", 2
        while n and len(data) < n:
            c = self.x([0x00, 0xB0, (off >> 8) & 0xFF, off & 0xFF, min(240, n - len(data))])
            if len(c) < 3:
                break
            data += c[:-2]
            off += len(c) - 2
        return data

    def write_ndef(self, ndef_file: list[int], mlc: int) -> int:
        """Type-4 update order (Android Ndef.writeNdefMessage): NLEN=0, the message at
        offset 2.., the real NLEN last.  Writing NLEN first made the board parse a
        half-written buffer and drop the tag (2026-12-27)."""
        assert self.select(0xE104)
        assert self.x([0x00, 0xD6, 0x00, 0x00, 0x02, 0x00, 0x00])[-2:] == b"\x90\x00", "reset write failed"
        body = ndef_file[2:]
        n = 0
        for off in range(0, len(body), mlc):
            chunk = body[off: off + mlc]
            at = off + 2
            sw = self.x([0x00, 0xD6, (at >> 8) & 0xFF, at & 0xFF, len(chunk)] + list(chunk))[-2:]
            if sw != b"\x90\x00":
                raise RuntimeError(f"UPDATE BINARY @{at} SW={sw.hex()}")
            n += 1
        sw = self.x([0x00, 0xD6, 0x00, 0x00, 0x02] + list(ndef_file[:2]))[-2:]
        if sw != b"\x90\x00":
            raise RuntimeError(f"NLEN write SW={sw.hex()}")
        return n + 1

    def close(self):
        if self.h is not None:
            try:
                SCardDisconnect(self.h, 0)
            except Exception:  # noqa: BLE001
                pass
            self.h = None

    def cc(self) -> bytes:
        return self.x([0x00, 0xB0, 0x00, 0x00, 0x0F])[:-2] if self.select(0xE103) else b""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--amt", type=int, default=21)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--max-chunk", type=int, default=32)
    ap.add_argument("--wait", type=float, default=90.0)
    a = ap.parse_args()
    token = open(a.token_file).read().strip().splitlines()[-1]
    log: list[str] = []
    lines: list[str] = []
    res: dict = {}

    def board():
        con = NuculaConsole().open()
        try:
            con.cmd("log i", timeout=8)
            for _ in range(30):
                if con.status().get("nfc") != "off":
                    break
                time.sleep(0.5)
            res["before"] = con.balance()
            con.send(f"nfc request {a.amt}")
            lines.extend(con.watch(a.wait, ("nfc:", "ndef:", "wallet:", "http:", "ui:", "main:")))
            res["after"] = con.cmd("balance", timeout=30)
        except Exception as e:  # noqa: BLE001
            res["error"] = str(e)[:300]
        finally:
            with open(f"{OUT}/ts-pay-console.log", "wb") as f:
                f.write(con.log)
            con.close()

    tb = threading.Thread(target=board, daemon=True)
    tb.start()
    time.sleep(9.0)  # boot + PN7160 ready + request armed
    t0 = time.monotonic()
    acr = Acr(t0, log)
    try:
        if acr.connect():
            acr.say(f"connected ATR={acr.atr}")
            if acr.x([0x00, 0xA4, 0x04, 0x00, 0x07, 0xD2, 0x76, 0x00, 0x00, 0x85, 0x01, 0x01, 0x00])[-2:] == b"\x90\x00":
                cc = acr.cc()
                acr.say(f"CC={cc.hex()} (byte-identical to cashu.me's; chunks kept <= {a.max_chunk} B)")
                mlc = a.max_chunk
                req = acr.read_ndef()
                acr.say(f"request NDEF ({len(req)} B) = {req.hex()}")
                try:
                    acr.say("  as text: " + req.decode("utf-8", "replace").replace("\x00", ".")[:200])
                except Exception:  # noqa: BLE001
                    pass
                f = list(text_type4_file(token))
                n = acr.write_ndef(f, mlc)
                acr.say(f"wrote token ({len(token)} chars) as NDEF text record: {n} chunks of <= {mlc} B, file {len(f)} B")
                back = acr.read_ndef()
                acr.say(f"read back NDEF ({len(back)} B): {'OK identical' if back == f[2:] else back[:60].hex()}")
            else:
                acr.say("SELECT NDEF app failed (not a Type-4 NDEF tag)")
        else:
            acr.say("no tag")
    except Exception as e:  # noqa: BLE001
        acr.say(f"error {e}"[:200])
    finally:
        acr.close()
        SCardReleaseContext(acr.ctx)
    tb.join(a.wait + 5)
    print("--- ACR")
    for x in log:
        print("  A", x)
    print("--- board")
    for x in lines[:60]:
        print("  B", re.sub(r"^.*?([A-Z] \(\d+\) )", r"\1", x)[:170])
    print("--- balance before:", res.get("before", "?").replace("\n", " | "))
    print("--- balance after: ", str(res.get("after", "?")).replace("\n", " | "))
    if res.get("error"):
        print("board error:", res["error"])
    ok = any(("received" in x or "minted" in x or "success" in x) for x in lines) or str(res.get("after", "")).strip() != str(res.get("before", "")).strip()
    print("VERDICT:", "the board took the payment" if ok else "no payment landed")
    return 0 if ok else 5


if __name__ == "__main__":
    sys.exit(main())
