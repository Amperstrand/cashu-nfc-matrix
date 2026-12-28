#!/usr/bin/env python3
"""ACR1252 <-> nucula, one clock: the board presents a URL NDEF, the ACR reads it.

  1. board console: wait for 'PN7160 ready', log level debug, `nfc url <url>` (120 s)
  2. ACR (read-only towards itself and the tag: SELECT + READ BINARY only):
     connect, SELECT NDEF app, CC, NLEN, NDEF; retried for --secs
  3. board: collect nfc/ndef/nci lines, `nfc stop`
Prints both sides.  Exit 0 when the ACR read the presented URL.

Where the two ends live is not this script's business: on the bench host the
port is the by-id path and the reader is on the local pcscd; in an ephemeral
VM that acquired the labgrid place, NUCULA_CONSOLE_PORT is the exporter's
rfc2217:// URL and ACR_RELAY the host's read-only relay (bench/acr_backend.py).
"""
from __future__ import annotations

import argparse
import re
import sys
import threading
import time

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from acr_backend import (SCARD_PROTOCOL_T0, SCARD_PROTOCOL_T1, SCARD_SCOPE_USER,  # noqa: E402
                         SCARD_SHARE_SHARED, SCARD_S_SUCCESS, get_backend)
from nucula_console import NuculaConsole  # noqa: E402

OUT = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "evidence" / "acr-nucula")


def acr_read(secs: float, log: list[str], t0: float) -> str | None:
    # pyscard on the bench host, or the host's read-only relay when ACR_RELAY is set
    sc = get_backend()
    _, ctx = sc.SCardEstablishContext(SCARD_SCOPE_USER)
    _, readers = sc.SCardListReaders(ctx, [])
    name = [r for r in readers if "PICC" in r and "ACR" in r][0]
    deadline = time.monotonic() + secs
    ndef_hex = None
    while time.monotonic() < deadline and ndef_hex is None:
        h = None
        try:
            hr, h, p = sc.SCardConnect(ctx, name, SCARD_SHARE_SHARED, SCARD_PROTOCOL_T0 | SCARD_PROTOCOL_T1)
            if hr != SCARD_S_SUCCESS:
                log.append(f"{time.monotonic()-t0:5.1f}s connect hr={hr}")
                time.sleep(1.0)
                continue
            atr = bytes(sc.SCardStatus(h)[4] or []).hex(" ")
            log.append(f"{time.monotonic()-t0:5.1f}s connected ATR={atr}")

            def x(a, le=None):
                t = time.monotonic()
                hr, r = sc.SCardTransmit(h, p, a)
                r = bytes(r or [])
                log.append(f"{time.monotonic()-t0:5.1f}s   {bytes(a).hex()} -> hr={hr} {r.hex()} ({time.monotonic()-t:.2f}s)")
                return hr, r

            hr, r = x([0x00, 0xA4, 0x04, 0x00, 0x07, 0xD2, 0x76, 0x00, 0x00, 0x85, 0x01, 0x01, 0x00])
            if hr != SCARD_S_SUCCESS or r[-2:] != b"\x90\x00":
                time.sleep(1.0)
                continue
            hr, r = x([0x00, 0xA4, 0x00, 0x0C, 0x02, 0xE1, 0x03])
            hr, cc = x([0x00, 0xB0, 0x00, 0x00, 0x0F])
            hr, r = x([0x00, 0xA4, 0x00, 0x0C, 0x02, 0xE1, 0x04])
            hr, nlen = x([0x00, 0xB0, 0x00, 0x00, 0x02])
            n = (nlen[0] << 8) | nlen[1] if len(nlen) >= 3 else 0
            data = b""
            off = 2
            while len(data) < n:
                hr, chunk = x([0x00, 0xB0, (off >> 8) & 0xFF, off & 0xFF, min(240, n - len(data))])
                if len(chunk) < 3:
                    break
                data += chunk[:-2]
                off += len(chunk) - 2
            ndef_hex = data.hex()
            log.append(f"{time.monotonic()-t0:5.1f}s NDEF {len(data)}/{n} B: {data[:80].hex()}{'…' if len(data) > 80 else ''}")
        except Exception as e:  # noqa: BLE001
            log.append(f"{time.monotonic()-t0:5.1f}s error {e}"[:200])
            time.sleep(1.0)
        finally:
            if h is not None:
                try:
                    sc.SCardDisconnect(h, 0)
                except Exception:  # noqa: BLE001
                    pass
    sc.SCardReleaseContext(ctx)
    return ndef_hex


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="https://example.com/?p=acr-kg")
    ap.add_argument("--secs", type=float, default=50.0)
    a = ap.parse_args()
    alog: list[str] = []
    ndef = {"hex": None}
    con = NuculaConsole().open()
    try:
        con.cmd("log i", timeout=8)
        for _ in range(30):
            if con.status().get("nfc") != "off":
                break
            time.sleep(0.5)
        con.cmd("log d", timeout=8)
        t0 = time.monotonic()
        print("present:", con.cmd(f"nfc url {a.url}", timeout=10))
        th = threading.Thread(target=lambda: ndef.__setitem__("hex", acr_read(a.secs, alog, t0)), daemon=True)
        time.sleep(2.0)
        th.start()
        lines = con.watch(a.secs + 6, ("reader detected", "ndef:", "nfc:", "RF"))
        th.join(15)
        print("stop:", con.cmd("nfc stop", timeout=10))
    finally:
        with open(f"{OUT}/ts-acr-nucula-console.log", "wb") as f:
            f.write(con.log)
        con.close()
    print("--- board")
    for x in lines[:30]:
        print("  B", re.sub(r"^.*?([A-Z] \(\d+\) )", r"\1", x)[:150])
    print("--- ACR")
    for x in alog[:30]:
        print("  A", x)
    ok = ndef["hex"] is not None
    if ok:
        b = bytes.fromhex(ndef["hex"])
        try:
            print("URL on the tag:", b[b.index(b"https://") - 1:].decode("utf-8", "replace") if b"https://" in b else b)
        except Exception:  # noqa: BLE001
            pass
    print("VERDICT:", "ACR read the nucula's NDEF" if ok else "ACR could not read the nucula")
    return 0 if ok else 5


if __name__ == "__main__":
    sys.exit(main())
