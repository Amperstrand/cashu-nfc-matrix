#!/usr/bin/env python3
"""nucula_console - drive the nucula wallet firmware console over USB-Serial/JTAG.

The bench nucula C3 (zeugmaster PCB, ESP32-C3 + PN7160) exposes its console on
the USB-Serial/JTAG CDC port.  Opening the port resets the chip once
(rst:0x15 USB_UART_CHIP_RESET) - dtr/rts are cleared before open, as every
tool for this board does.  After ~15 s (the firmware's WiFi wait) the prompt
``nucula> `` appears; the console stays usable offline ("wifi failed,
continuing offline").

Console vocabulary observed 2026-12-26 (boltcard-bench nucula variant)::

    help | status | balance | unit [<name>]
    receive <cashuA-token>            (token in, over the console)
    mint [list|add <url>|remove <idx>|info]
    invoice <amount> [u=|m=|w=] | claim <quote_id> [m=|w=] | melt <request>
    stickup                           (drain the wallet into v4 tokens)
    seed [show|generate|restore|wipe]
    nfc [request <amt>|url <https-url>|ndef <hex>|stop]
    keypad | i2cscan | i2crecover | wstat | reboot | heap | tasks | log | bench | selftest

ESP-IDF log lines (``I (123) tag: msg``) that arrive between the echo and the
prompt are stripped from command output and kept in ``self.log``.

Usage (CLI)::

    python3 bench/nucula_console.py status
    python3 bench/nucula_console.py cmd 'nfc url https://example.com/' --watch 60
    python3 bench/nucula_console.py cmd selftest --port /dev/ttyACM2 --log out.log

Labgrid: acquire ``nucula-c3`` (or ``ccid-nucula``) before opening the port;
never run two of these against the board at once.

Where the port is: the by-id path above on the bench host (ai-legion-small);
on any other machine — a VM that acquired the place from the host's labgrid —
any pyserial URL, from ``--port`` or ``NUCULA_CONSOLE_PORT``: the host's TCP
serial relay (``socket://address:port``, tools/labgrid/serial_relay.py, address
and port from ``labgrid-client env``), or RFC2217 (``rfc2217://host:port``)
when the console is served as a labgrid serial port instead.  Opening it
resets the chip either way.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time

try:
    import serial
except ImportError:  # pragma: no cover - the bench host has pyserial
    serial = None

BY_ID = (
    "/dev/serial/by-id/"
    "usb-Espressif_USB_JTAG_serial_debug_unit_90:DA:72:9A:50:18-if00"
)
ENV_PORT = "NUCULA_CONSOLE_PORT"
PROMPT = b"nucula> "
LOG_LINE = re.compile(rb"^[A-Z] \(\d+\) [A-Za-z0-9_.\-]+: ")


class ConsoleError(RuntimeError):
    pass


def resolve_port(explicit: str | None = None) -> str:
    """The argument, else $NUCULA_CONSOLE_PORT, else the bench host's by-id path.
    A value with ``://`` is a pyserial URL (rfc2217:// through a labgrid exporter)."""
    return explicit or os.environ.get(ENV_PORT) or BY_ID


class NuculaConsole:
    """One open console session.  Use as a context manager."""

    def __init__(self, port: str | None = None, baud: int = 115200, boot_timeout: float = 45.0, serial_factory=None):
        if serial is None and serial_factory is None:
            raise ConsoleError("pyserial is not installed")
        self.serial_factory = serial_factory or serial.Serial  # tests inject a fake
        self.port = resolve_port(port)
        self.baud = baud
        self.boot_timeout = boot_timeout
        self.ser: "serial.Serial | None" = None
        self.boot_log = b""
        self.log = b""  # every byte seen, for evidence

    # -- lifecycle ---------------------------------------------------------
    def open(self) -> "NuculaConsole":
        if self.serial_factory is serial.Serial and "://" in self.port:
            # a pyserial URL: only pyserial's own factory builds the handler for it,
            # and the rfc2217 handler takes no write_timeout (pyserial 3.5)
            s = serial.serial_for_url(self.port, baudrate=self.baud, timeout=0.05, do_not_open=True)
        else:
            s = self.serial_factory()
            s.port, s.baudrate = self.port, self.baud
            s.timeout, s.write_timeout = 0.05, 2.0
        s.dtr = False
        s.rts = False
        try:
            s.open()
        except Exception as e:  # noqa: BLE001
            raise ConsoleError(f"cannot open {self.port}: {e}") from e
        s.dtr = False
        s.rts = False
        self.ser = s
        buf = b""
        t0 = time.monotonic()
        try:
            while time.monotonic() - t0 < self.boot_timeout:
                chunk = s.read(4096)
                if chunk:
                    buf += chunk
                    if PROMPT in buf:  # seen anywhere: async log lines may follow it at once
                        break
                else:
                    time.sleep(0.02)
        except serial.SerialException as e:
            # the far end went away (a relay that closed, a socket that dropped)
            buf += f"\n[{type(e).__name__}: {e}]".encode()
        self.boot_log = buf
        self.log += buf
        if PROMPT not in buf:
            s.close()
            self.ser = None
            raise ConsoleError(
                "no nucula> prompt within %.0fs; boot tail: %r"
                % (self.boot_timeout, buf[-300:])
            )
        return self

    def close(self) -> None:
        if self.ser is not None:
            try:
                self.ser.close()
            finally:
                self.ser = None

    def __enter__(self) -> "NuculaConsole":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()

    # -- I/O ---------------------------------------------------------------
    def _read_until_prompt(self, timeout: float, since: int) -> None:
        """Block until the prompt is the last thing received after `since`."""
        assert self.ser is not None
        s = self.ser
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            chunk = s.read(4096)
            if chunk:
                self.log += chunk
                if PROMPT in self.log[since:]:  # answered, even if log lines trail it
                    return
            else:
                time.sleep(0.01)
        raise ConsoleError(f"no prompt within {timeout:.0f}s")

    @staticmethod
    def _answer(raw: bytes) -> bytes:
        """The command's own output: from the echo up to the prompt that ends it."""
        return raw.split(PROMPT, 1)[0]

    def cmd(self, line: str, timeout: float = 20.0) -> str:
        """Send one command, return its output without the echo, log lines and prompt."""
        assert self.ser is not None
        self.ser.reset_input_buffer()  # stale async output is not this command's
        since = mark = len(self.log)
        self.ser.write((line + "\n").encode())
        self.ser.flush()
        self._read_until_prompt(timeout, since)
        raw = self._answer(self.log[mark:])
        out = []
        lines = raw.decode("utf-8", "replace").replace("\r", "").split("\n")
        for ln in lines:
            if ln.strip() == line or ln.strip() == "nucula>":
                continue
            if not ln.strip() or LOG_LINE.match(ln.encode()):
                continue
            out.append(ln)
        return "\n".join(out)

    def send(self, line: str) -> None:
        """Write one line without waiting for the prompt (for commands that
        block until an event, e.g. `nfc request` on stock nucula main)."""
        assert self.ser is not None
        self.ser.reset_input_buffer()
        self.ser.write((line + "\n").encode())
        self.ser.flush()

    def watch(self, secs: float, patterns=()) -> list[str]:
        """Read raw console for `secs`; return lines matching any byte pattern."""
        assert self.ser is not None
        pats = [p.encode() if isinstance(p, str) else p for p in patterns]
        hits: list[str] = []
        tail = b""
        t0 = time.monotonic()
        while time.monotonic() - t0 < secs:
            chunk = self.ser.read(4096)
            if not chunk:
                time.sleep(0.02)
                continue
            self.log += chunk
            tail += chunk
            while b"\n" in tail:
                ln, tail = tail.split(b"\n", 1)
                if not pats or any(p in ln for p in pats):
                    hits.append(ln.decode("utf-8", "replace").strip())
        return hits

    # -- vocabulary --------------------------------------------------------
    def status(self) -> dict[str, str]:
        kv = {}
        for ln in self.cmd("status").splitlines():
            if ":" in ln:
                k, v = ln.split(":", 1)
                kv[k.strip()] = v.strip()
        return kv

    def balance(self) -> str:
        return self.cmd("balance")

    def nfc_url(self, url: str, watch_secs: float = 0.0) -> list[str]:
        out = self.cmd(f"nfc url {url}", timeout=10)
        lines = [ln for ln in out.splitlines() if ln.strip()]
        if watch_secs:
            lines += self.watch(watch_secs, ("reader detected", "ndef:", "nfc:"))
        return lines

    def nfc_request(self, amount: int, timeout: float = 150.0) -> str:
        """Present a NUT-18 request over card emulation and block until the
        firmware reports the outcome (or `timeout`)."""
        return self.cmd(f"nfc request {int(amount)}", timeout=timeout)

    def nfc_stop(self) -> str:
        return self.cmd("nfc stop", timeout=10)

    def mint_add(self, url: str) -> str:
        return self.cmd(f"mint add {url}", timeout=30)

    def mint_list(self) -> str:
        return self.cmd("mint list", timeout=15)

    def invoice(self, amount: int, unit: str = "sat") -> str:
        return self.cmd(f"invoice {int(amount)} u={unit}", timeout=30)

    def claim(self, quote_id: str, unit: str = "sat") -> str:
        return self.cmd(f"claim {quote_id} u={unit}", timeout=60)

    def receive(self, token: str, timeout: float = 60.0) -> str:
        """Redeem a cashu token into the wallet (no NFC involved)."""
        return self.cmd(f"receive {token}", timeout=timeout)

    def stickup(self, timeout: float = 90.0) -> str:
        return self.cmd("stickup", timeout=timeout)

    def heap(self) -> str:
        return self.cmd("heap")

    def selftest(self, timeout: float = 120.0) -> str:
        return self.cmd("selftest", timeout=timeout)


def await_nfc_ready(con: "NuculaConsole", timeout_s: float = 20.0) -> float:
    """Seconds waited until status.nfc leaves 'off'; -1.0 if it never does.

    The PN7160 comes up AFTER the prompt (CORE_RESET ... 'nfc: PN7160 ready'):
    ~0-1 s on a plain boot, ~2.5-5.5 s once an HTTPS mint is configured and the
    boot fetches its keysets first (2026-12-27). Before that every nfc command
    answers 'error: NFC not available'."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        if con.status().get("nfc", "off") != "off":
            return round(time.monotonic() - t0, 1)
        time.sleep(0.4)
    return -1.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="verb", required=True)
    for name in ("status", "balance", "heap", "tasks", "help", "wstat", "selftest", "bench"):
        p = sub.add_parser(name)
        p.set_defaults(_simple=name)
    c = sub.add_parser("cmd")
    c.add_argument("line", nargs="+")
    c.add_argument("--watch", type=float, default=0.0)
    c.add_argument("--timeout", type=float, default=20.0)
    c.set_defaults(_simple=None)
    ap.add_argument("--port", default=None,
                    help="by-id path or pyserial URL (default: $NUCULA_CONSOLE_PORT, else the bench path)")
    ap.add_argument("--log", default=None, help="append every byte seen to this file")
    ap.add_argument("--boot-timeout", type=float, default=45.0)
    a = ap.parse_args()

    con = NuculaConsole(a.port, boot_timeout=a.boot_timeout)
    try:
        con.open()
        boot = con.boot_log.decode("utf-8", "replace")
        idf = next((ln for ln in boot.splitlines() if "ESP-IDF v" in ln), "?")
        print(f"[boot] {idf.strip()}  (prompt after {len(boot)} bytes)")
        if a.verb == "cmd":
            out = con.cmd(" ".join(a.line), timeout=a.timeout)
            extra = con.watch(a.watch, ("reader detected", "ndef:", "nfc:")) if a.watch else []
            print(out)
            for ln in extra:
                print("  |", ln)
        else:
            print(con.cmd(a._simple, timeout=120.0 if a._simple in ("selftest", "bench") else 20.0))
    finally:
        if a.log:
            with open(a.log, "ab") as f:
                f.write(con.log)
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
