#!/usr/bin/env python3
"""nucula_geometry_probe - find out electronically WHICH reader the nucula board
sits in the field of, without touching the phone's screen and without writing
to any tag.

The position of the board is never detected by the matrix suites (docs/
geometry.md: "declared, never detected"); this probe turns it into a fact:

  1. the nucula presents a one-record URL NDEF over card emulation (`nfc url`);
  2. for --secs the probe watches three witnesses:
       - the nucula console: "nfc: reader detected" / "ndef: SELECT" lines,
       - the phone's logcat: NFC tag dispatch lines (passive: the phone's own
         discovery polling needs no app in the foreground),
       - the ACR1252U PICC slot's card ATR (read-only SCardStatus polling;
         only with --acr and the ref-acr1252-small place held);
  3. verdict: phone | acr1252 | both | none, plus the state of the phone
     (screen, keyguard, NFC service) and of the board (WiFi, prompt).

It NEVER puts the phone to sleep: a sleep/wake on a phone with a lock
credential locks it until a human types the PIN (2026-12-26, session #309).
It reads `dumpsys lock_settings` so the report says whether a future
screen off/on to re-arm Samsung's tag discovery would be safe.

Usage:
    python3 bench/nucula_geometry_probe.py [--secs 60] [--acr] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time

sys.path.insert(0, "bench")
from nucula_console import NuculaConsole, await_nfc_ready  # noqa: E402

PHONE = "RF8NB01ZYAH"
# Tag-dispatch lines only. A bare "dispatch" matched ViewRootImpl's
# "dispatchDetachedFromWindow" (2026-12-27: a concurrent wallet test made the
# verdict say "phone" while the board saw no reader at all).
PHONE_NFC_PATTERNS = (
    "NfcDispatcher", "TagDispatch", "dispatchTag", "IsoDep", "Ndef ",
    "TAG_DISCOVERED", "NfcTag", "NDEF", "ReaderMode",
)


def phone_facts(serial: str) -> dict[str, str]:
    def sh(*a: str) -> str:
        try:
            out = subprocess.run(["adb", "-s", serial, *a], capture_output=True, text=True, timeout=25)
            return out.stdout
        except Exception as e:  # noqa: BLE001
            return f"<adb error: {e}>"

    f: dict[str, str] = {}
    state = sh("get-state").strip()
    f["adb_state"] = state
    if state != "device":
        return f
    nfc = sh("shell", "dumpsys", "nfc")
    for ln in nfc.splitlines():
        if ln.startswith(("State:", "Screen State:")):
            k, _, v = ln.partition(":")
            f["nfc_" + k.strip().lower().replace(" ", "_")] = v.strip()
    policy = sh("shell", "dumpsys", "window", "policy")
    for key in ("showing=", "secure="):
        for ln in policy.splitlines():
            if ln.strip().startswith(key):
                f["keyguard_" + key[:-1]] = ln.strip().split("=")[1]
                break
    lock = sh("shell", "dumpsys", "lock_settings")
    cred = [ln.split(":", 1)[1].strip() for ln in lock.splitlines() if "CredentialType:" in ln]
    f["lock_credential"] = cred[0] if cred else "?"
    f["sleep_is_safe"] = "no" if (f.get("lock_credential") not in (None, "None", "none") and f.get("keyguard_secure") == "true") else "check"
    return f


class LogcatWatch(threading.Thread):
    def __init__(self, serial: str):
        super().__init__(daemon=True)
        self.serial, self.hits, self.proc = serial, [], None

    def run(self) -> None:
        try:
            self.proc = subprocess.Popen(
                ["adb", "-s", self.serial, "logcat", "-v", "time", "-T", "1"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, start_new_session=True,
            )
            assert self.proc.stdout is not None
            for ln in self.proc.stdout:
                if any(p in ln for p in PHONE_NFC_PATTERNS) and "mTagName" not in ln:
                    self.hits.append(ln.rstrip()[:200])
        except Exception:  # noqa: BLE001
            pass

    def stop(self) -> None:
        if self.proc:
            try:
                self.proc.kill()
            except Exception:  # noqa: BLE001
                pass


class AtrWatch(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.seen: list[str] = []
        self.error = ""

    def run(self) -> None:
        try:
            from smartcard.scard import (  # noqa: WPS433
                SCARD_PROTOCOL_T0, SCARD_PROTOCOL_T1, SCARD_SCOPE_USER, SCARD_SHARE_SHARED,
                SCARD_S_SUCCESS, SCardConnect, SCardDisconnect, SCardEstablishContext,
                SCardListReaders, SCardReleaseContext, SCardStatus,
            )
        except Exception as e:  # noqa: BLE001
            self.error = f"pyscard: {e}"
            return
        _, ctx = SCardEstablishContext(SCARD_SCOPE_USER)
        _, readers = SCardListReaders(ctx, [])
        picc = [r for r in readers if "PICC" in r and "ACR" in r]
        if not picc:
            self.error = "no ACR PICC reader in pcscd"
            return
        t0 = time.monotonic()
        while time.monotonic() - t0 < 600:
            hr, h, _ = SCardConnect(ctx, picc[0], SCARD_SHARE_SHARED, SCARD_PROTOCOL_T0 | SCARD_PROTOCOL_T1)
            if hr == SCARD_S_SUCCESS:
                st = SCardStatus(h)
                atr = bytes(st[4] or []).hex(" ")
                SCardDisconnect(h, 0)
                if not self.seen or self.seen[-1] != atr:
                    self.seen.append(atr)
            time.sleep(0.4)


def run_probe(secs: float = 60.0, url: str = "https://example.com/?p=nucula-geometry-probe",
              acr: bool = False, phone: bool = True, serial: str = PHONE) -> tuple[dict, int]:
    """The whole probe as one function (the CLI and the T6 suite share it)."""
    rep: dict[str, object] = {"started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    rep["phone"] = phone_facts(serial) if phone else {}
    cat = None
    if phone and rep["phone"].get("adb_state") == "device":
        cat = LogcatWatch(serial)
        cat.start()
    atr = None
    if acr:
        atr = AtrWatch()
        atr.start()
    board: dict[str, object] = {}
    hits: list[str] = []
    try:
        with NuculaConsole() as con:
            board["status"] = con.status()
            con.cmd("log i", timeout=5)
            board["nfc_ready_wait_s"] = await_nfc_ready(con)  # 'error: NFC not available' before
            board["nfc_at_present"] = con.status().get("nfc")
            out = con.cmd(f"nfc url {url}", timeout=10)
            if "unknown" in out.lower() or "nfc url" in out.lower() and "presenting" not in out:
                # stock nucula main has no `nfc url`: present a 1-sat NUT-18
                # request instead (the command may block until paid/timeout,
                # so it is written without waiting for the prompt)
                con.send("nfc request 1")
                out = "presenting NUT-18 request (nfc request 1)"
            board["present"] = out
            hits = con.watch(secs, ("reader detected", "ndef:", "nfc:"))
            try:
                board["stop"] = con.cmd("nfc stop", timeout=10)
            except Exception as e:  # noqa: BLE001  (still blocked in the request)
                board["stop"] = f"nfc stop not answered: {e}"[:200]
    except Exception as e:  # noqa: BLE001
        board["error"] = str(e)[:400]
    if cat:
        time.sleep(2.0)
        cat.stop()
    if atr:
        time.sleep(1.0)
    rep["board"] = board
    rep["nucula_log"] = hits
    rep["phone_logcat"] = cat.hits[-20:] if cat else []
    rep["acr_atrs"] = atr.seen if atr else None
    rep["acr_error"] = atr.error if atr else None

    reader = any("reader detected" in h for h in hits)
    on_acr = bool(atr and atr.seen and any(t != "3b 81 80 01 80 80" for t in atr.seen))
    on_phone = bool(cat and cat.hits)
    # the board's own "reader detected" is the arbiter: logcat lines alone
    # (any app's NDEF/NfcDispatcher chatter) never make a coupling verdict
    verdict = ([n for n, ok in (("phone", on_phone), ("acr1252", on_acr)) if ok]
               if reader else [])
    rep["verdict"] = {
        "reader_in_field": reader,
        "coupled_to": ("both" if len(verdict) > 1 else verdict[0] if verdict
                       else "unknown" if reader else "none"),
        "one_line": (
            "a reader activated the nucula tag; coupled to: " + ", ".join(verdict or "an unidentified reader")
            if reader else "no reader activated the nucula tag in %.0fs: the board sits in nobody's field" % secs
        ),
    }
    return rep, (0 if reader else 5)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--secs", type=float, default=60.0)
    ap.add_argument("--url", default="https://example.com/?p=nucula-geometry-probe")
    ap.add_argument("--acr", action="store_true", help="also poll the ACR1252 PICC ATR (hold ref-acr1252-small first)")
    ap.add_argument("--no-phone", action="store_true")
    ap.add_argument("--serial", default=PHONE)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    rep, rc = run_probe(a.secs, a.url, a.acr, not a.no_phone, a.serial)
    text = json.dumps(rep, indent=1, default=str)
    print(text)
    if a.json:
        with open(a.json, "w") as f:
            f.write(text + "\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
