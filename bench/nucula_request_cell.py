#!/usr/bin/env python3
"""nucula_request_cell - the two "phone reads the nucula" cells, timed on one clock.

  --amount N     nucula presents a NUT-18 request for N sat (`nfc request N`);
                 the phone (cashu.me Send -> Tap, reader mode) reads it and
                 pays. Records the board's console lines and the phone's
                 screens/logcat with timestamps relative to `nfc request`.
  --url URL      nucula presents a one-record URL NDEF (`nfc url URL`); records
                 what the phone's NfcDispatcher does with the URI (no wallet
                 involved), then presses BACK once.

Never sleeps the phone. Never two console sessions: the whole board side runs
under flock /tmp/nucula-console.lock.

Usage:
    python3 bench/nucula_request_cell.py --amount 21 --out evidence/<d>/req-21-01
    python3 bench/nucula_request_cell.py --url https://example.com/?p=nightshift-1 \
        --out evidence/<d>/url-01
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, "bench")
sys.path.insert(0, ".")
from nucula_console import LOG_LINE, NuculaConsole  # noqa: E402

PHONE = "RF8NB01ZYAH"
LOCK = "/tmp/nucula-console.lock"


class ConsoleReader(threading.Thread):
    """Every console line with its arrival time (monotonic), from one open port.
    THE only reader of the port while it runs (two threads reading one pyserial
    object raise 'multiple access on port'). cmd() goes through it too."""

    def __init__(self, con: NuculaConsole):
        super().__init__(daemon=True)
        self.con, self.lines, self.tail, self.stop_flag = con, [], b"", False

    def run(self) -> None:
        t_end = time.monotonic() + 900
        while not self.stop_flag and time.monotonic() < t_end:
            assert self.con.ser is not None
            chunk = self.con.ser.read(4096)
            if not chunk:
                time.sleep(0.01)
                continue
            self.con.log += chunk
            self.tail += chunk
            while b"\n" in self.tail:
                ln, self.tail = self.tail.split(b"\n", 1)
                self.lines.append((time.monotonic(), ln.decode("utf-8", "replace").strip()))

    def send(self, line: str) -> None:
        assert self.con.ser is not None
        self.con.ser.write((line + "\n").encode())
        self.con.ser.flush()

    def cmd(self, line: str, timeout: float = 15.0) -> str:
        """One command through the single reader; '' answer on no prompt."""
        mark = len(self.lines)
        self.send(line)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if b"nucula> " in self.tail:
                break
            time.sleep(0.05)
        else:
            return f"not answered within {timeout:.0f}s"
        out = []
        for _, ln in self.lines[mark:]:
            if ln == line or ln == "nucula>" or not ln or LOG_LINE.match(ln.encode()):
                continue
            out.append(ln)
        return "\n".join(out)


class Logcat(threading.Thread):
    def __init__(self, serial: str):
        super().__init__(daemon=True)
        self.serial, self.lines, self.proc = serial, [], None

    def run(self) -> None:
        self.proc = subprocess.Popen(
            ["adb", "-s", self.serial, "logcat", "-v", "time", "-T", "1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, start_new_session=True)
        assert self.proc.stdout is not None
        for ln in self.proc.stdout:
            if any(p in ln for p in ("Nfc", "nfc", "NDEF", "IsoDep", "cashu", "cdk", "HostApdu",
                                     "Dispatcher", "dispatch", "Reader")):
                self.lines.append((time.monotonic(), ln.rstrip()[:260]))

    def stop(self) -> None:
        if self.proc:
            self.proc.kill()


def screen(serial: str) -> str:
    from drivers import ui
    try:
        return ui.screen_text(serial)
    except Exception as e:  # noqa: BLE001
        return f"<dump failed: {e}>"


def phone_balance(serial: str):
    from drivers.cashu_me import CashuMeDriver
    d = CashuMeDriver(serial)
    try:
        return {"total": d.balance_sats(), "by_mint": d.balance_by_mint()}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


def await_nfc_ready(con: NuculaConsole, timeout_s: float = 20.0) -> float:
    """The PN7160 comes up ~5.5 s AFTER the prompt (CORE_RESET ... 'PN7160
    ready'); until then the firmware answers `nfc request` with 'error: NFC not
    available' (seen 2026-12-27). Poll status.nfc until it leaves 'off'."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        if con.status().get("nfc", "off") != "off":
            return round(time.monotonic() - t0, 1)
        time.sleep(0.4)
    return -1.0


def run_request(amount: int, out: Path, watch_s: float, confirm_tap: str | None = None) -> dict:
    from drivers import ui
    from drivers.cashu_me import CashuMeDriver

    out.mkdir(parents=True, exist_ok=True)
    rep: dict = {"cell": "nfc request", "amount": amount,
                 "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    d = CashuMeDriver(PHONE)
    d.wake()
    d.go_home()
    rep["phone_balance_before"] = phone_balance(PHONE)
    cat = Logcat(PHONE)
    cat.start()
    # 1. phone into reader mode FIRST, so the timing measures the board's side
    d.open_send_tap()
    rep["phone_screen_at_start"] = screen(PHONE)
    t_open = time.monotonic()
    # 2. board side under the console lock
    import fcntl
    lk = open(LOCK, "w")
    fcntl.flock(lk, fcntl.LOCK_EX)
    con = NuculaConsole()
    con.open()
    try:
        rep["board_boot_s"] = round(time.monotonic() - t_open, 1)
        rep["nfc_ready_wait_s"] = await_nfc_ready(con)
        rep["board_status"] = con.status()
        con.cmd("log i", timeout=5)
        rep["board_balance_before"] = con.balance()
        rep["board_mints"] = con.mint_list()
        rd = ConsoleReader(con)
        rd.start()
        time.sleep(0.5)  # let the reader own the port before anything arrives
        t0 = time.monotonic()
        rd.send(f"nfc request {amount}")
        rep["t_request_sent"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        marks: dict[str, float] = {}
        done = None
        last_screen = ""
        screens: list[list] = []
        t_seen = 0.0
        while time.monotonic() - t0 < watch_s:
            for t, ln in list(rd.lines):
                key = None
                if "reader detected" in ln and "reader_detected" not in marks:
                    key = "reader_detected"
                elif "NDEF written" in ln and "ndef_written" not in marks:
                    key = "ndef_written"
                elif "cashu token" in ln and "token_on_board" not in marks:
                    key = "token_on_board"
                elif ("received" in ln or "swap" in ln) and "board_received" not in marks:
                    key = "board_received"
                elif "payment timeout" in ln and "board_timeout" not in marks:
                    key, done = "board_timeout", "timeout"
                if key:
                    marks[key] = round(t - t0, 3)
            if "board_received" in marks and time.monotonic() - t0 > marks["board_received"] + 4:
                done = done or "received"
            if done:
                break
            # the phone's screens as they change (uiautomator; FLAG_SECURE-safe)
            if time.monotonic() - t_seen > 1.0:
                t_seen = time.monotonic()
                s = screen(PHONE)
                if s != last_screen:
                    last_screen = s
                    screens.append([round(time.monotonic() - t0, 2), s[:400]])
                    if confirm_tap and any(confirm_tap in ln for ln in s.splitlines()):
                        x, y = None, None
                        for n in ui.nodes(ui.dump(PHONE)):
                            if n["text"] == confirm_tap:
                                x, y = ui.bounds_center(n["bounds"])
                        if x is not None:
                            ui.adb(PHONE, "shell", "input", "tap", str(x), str(y))
                            marks["confirm_tapped"] = round(time.monotonic() - t0, 3)
            time.sleep(0.3)
        # settle: let trailing lines (balance save, prompt) arrive
        time.sleep(3)
        last_screen = screen(PHONE)
        rep["phone_screens"] = screens
        rep["phone_screen_after"] = last_screen
        rep["marks_s"] = marks
        rep["outcome"] = done or "watch_expired"
        rep["console_lines"] = [[round(t - t0, 3), ln] for t, ln in rd.lines]
        n0 = len(rd.lines)
        rep["nfc_stop"] = rd.cmd("nfc stop", timeout=20)
        time.sleep(1.0)
        rep["console_lines"] += [[round(t - t0, 3), ln] for t, ln in rd.lines[n0:]]
        rd.stop_flag = True
        rd.join(3)
        try:
            rep["board_balance_after"] = con.balance()
            rep["board_wstat"] = con.cmd("wstat", timeout=10)
        except Exception as e:  # noqa: BLE001
            rep["board_after_error"] = str(e)[:200]
        (out / "console.log").write_bytes(con.log)
    finally:
        con.close()
        fcntl.flock(lk, fcntl.LOCK_UN)
        lk.close()
    time.sleep(1)
    cat.stop()
    rep["phone_logcat"] = [[round(t - t0, 3), ln] for t, ln in cat.lines if t >= t0 - 2]
    # phone back to the wallet home; a result screen's Done/BACK is harmless
    for _ in range(4):
        if "Contactless" not in screen(PHONE):
            break
        ui.adb(PHONE, "shell", "input", "keyevent", "KEYCODE_BACK")
        time.sleep(1.0)
    try:
        d.go_home()
        rep["phone_balance_after"] = phone_balance(PHONE)
    except Exception as e:  # noqa: BLE001
        rep["phone_home_error"] = str(e)[:200]
    rep["duration_s"] = round(time.monotonic() - t0, 1)
    (out / "report.json").write_text(json.dumps(rep, indent=1) + "\n")
    return rep


def run_url(url: str, out: Path, watch_s: float) -> dict:
    from drivers import ui

    out.mkdir(parents=True, exist_ok=True)
    rep: dict = {"cell": "nfc url", "url": url,
                 "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    rep["focus_before"] = ui.current_focus(PHONE)
    cat = Logcat(PHONE)
    cat.start()
    import fcntl
    lk = open(LOCK, "w")
    fcntl.flock(lk, fcntl.LOCK_EX)
    con = NuculaConsole()
    con.open()
    try:
        rep["nfc_ready_wait_s"] = await_nfc_ready(con)
        rep["board_status"] = con.status()
        con.cmd("log i", timeout=5)
        rd = ConsoleReader(con)
        rd.start()
        time.sleep(0.5)
        t0 = time.monotonic()
        rd.send(f"nfc url {url}")
        marks: dict[str, float] = {}
        while time.monotonic() - t0 < watch_s:
            for t, ln in list(rd.lines):
                if "reader detected" in ln and "reader_detected" not in marks:
                    marks["reader_detected"] = round(t - t0, 3)
            if any("dispatch" in ln.lower() or "ndef" in ln.lower() for _, ln in cat.lines if _ >= t0):
                if "phone_dispatch" not in marks:
                    marks["phone_dispatch"] = round(time.monotonic() - t0, 3)
            if "reader_detected" in marks and "phone_dispatch" in marks:
                time.sleep(3)
                break
            time.sleep(0.5)
        rep["marks_s"] = marks
        rep["focus_after"] = ui.current_focus(PHONE)
        rep["screen_after"] = screen(PHONE)
        rep["console_lines"] = [[round(t - t0, 3), ln] for t, ln in rd.lines]
        n0 = len(rd.lines)
        rep["nfc_stop"] = rd.cmd("nfc stop", timeout=20)
        time.sleep(1.0)
        rep["console_lines"] += [[round(t - t0, 3), ln] for t, ln in rd.lines[n0:]]
        rd.stop_flag = True
        rd.join(3)
        (out / "console.log").write_bytes(con.log)
    finally:
        con.close()
        fcntl.flock(lk, fcntl.LOCK_UN)
        lk.close()
    time.sleep(1)
    cat.stop()
    rep["phone_logcat"] = [[round(t - t0, 3), ln] for t, ln in cat.lines if t >= t0 - 2]
    # one BACK: enough to leave whatever the dispatch opened; do not browse
    ui.adb(PHONE, "shell", "input", "keyevent", "KEYCODE_BACK")
    time.sleep(1.0)
    rep["focus_after_back"] = ui.current_focus(PHONE)
    (out / "report.json").write_text(json.dumps(rep, indent=1) + "\n")
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--amount", type=int)
    ap.add_argument("--url")
    ap.add_argument("--out", required=True)
    ap.add_argument("--watch", type=float, default=150.0)
    ap.add_argument("--confirm-tap", default=None,
                    help="exact button text to tap if it appears on the phone during the exchange")
    a = ap.parse_args()
    rep = (run_url(a.url, Path(a.out), a.watch) if a.url
           else run_request(a.amount, Path(a.out), a.watch, a.confirm_tap))
    print(json.dumps({k: v for k, v in rep.items() if k not in ("console_lines", "phone_logcat")}, indent=1))
    return 0 if rep.get("outcome") in ("received", None) else 5


if __name__ == "__main__":
    sys.exit(main())
