"""nucula_console parsing against a scripted serial port - plain pytest, no hardware.

The bytes below are the shapes the bench board produced on 2026-12-26 (session
#309): the echo, ESP-IDF log lines interleaved with command output (the WiFi
supervisor keeps logging after "wifi failed, continuing offline"), and the
prompt without a trailing newline.
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, "bench")
from nucula_console import ConsoleError, NuculaConsole  # noqa: E402

BOOT = (
    b"rst:0x15 (USB_UART_CHIP_RESET),boot:0xd (SPI_FAST_FLASH_BOOT)\r\n"
    b"I (24) boot: ESP-IDF v5.5.5 2nd stage bootloader\r\n"
    b"E (15309) nucula: wifi failed, continuing offline\r\n"
    b"nucula> "
)
SCRIPT = {
    "status": "wifi:    disconnected\nnfc:     idle\nheap:    158804 bytes free\nunit:    sat (default)\nmints:   0/3\n",
    "help": "Available commands:\n  help          - show this help\n",
    "nfc url https://example.com/": (
        "I (20043) ndef: NDEF raw message set: 26 bytes (1 record(s))\n"
        "presenting URL via NFC (26 bytes, 120s): https://example.com/\n"
    ),
    "nfc stop": "nfc stopped\n",
    "log i": "log level 'i' set for *\n",
    "selftest": "running self-tests (details logged at info level)...\nI (21213) crypto_test: all crypto tests passed\nself-tests PASSED\n",
}
NOISE = b"W (7567) wifi: disconnected, reason: 201\r\n"


class FakeSerial:
    def __init__(self, chunk_delay: float = 0.0):
        self.port = self.baudrate = None
        self.timeout = self.write_timeout = None
        self.dtr = self.rts = True
        self.out = b""
        self.written: list[bytes] = []
        self.chunk_delay = chunk_delay

    def open(self):
        self.out += BOOT

    def close(self):
        pass

    def write(self, b: bytes) -> int:
        self.written.append(b)
        line = b.decode().strip()
        resp = SCRIPT.get(line, f"unknown command: {line}\n")
        self.out += (line + "\n").encode() + NOISE + resp.encode() + b"nucula> "
        return len(b)

    def flush(self):
        pass

    def reset_input_buffer(self):
        pass

    def read(self, n: int = 1) -> bytes:
        chunk, self.out = self.out[:n], self.out[n:]
        if self.chunk_delay:
            time.sleep(self.chunk_delay)
        return chunk


def test_open_waits_for_prompt_and_keeps_boot_log():
    con = NuculaConsole(serial_factory=FakeSerial).open()
    assert b"ESP-IDF v5.5.5" in con.boot_log
    con.close()


def test_cmd_strips_echo_log_lines_and_prompt():
    with NuculaConsole(serial_factory=FakeSerial) as con:
        out = con.cmd("status")
    assert out == "wifi:    disconnected\nnfc:     idle\nheap:    158804 bytes free\nunit:    sat (default)\nmints:   0/3"
    assert "wifi: disconnected, reason: 201" not in out  # the supervisor noise is not ours
    assert con.log.endswith(b"nucula> ")


def test_status_is_a_dict():
    with NuculaConsole(serial_factory=FakeSerial) as con:
        st = con.status()
    assert st["nfc"] == "idle"
    assert st["wifi"] == "disconnected"
    assert st["mints"] == "0/3"


def test_nfc_url_returns_banner_lines():
    with NuculaConsole(serial_factory=FakeSerial) as con:
        lines = con.nfc_url("https://example.com/")
    assert lines == ["presenting URL via NFC (26 bytes, 120s): https://example.com/"]
    # the NDEF log line is kept in the raw log, never in command output
    assert b"ndef: NDEF raw message set" in con.log


def test_selftest_result_is_surfaced():
    with NuculaConsole(serial_factory=FakeSerial) as con:
        out = con.selftest()
    assert out.endswith("self-tests PASSED")


def test_watch_collects_matching_lines_only():
    class Tag(FakeSerial):
        fed = False
        opened = False

        def open(self):
            super().open()
            self.opened = True

        def read(self, n: int = 1) -> bytes:
            if self.opened and not self.fed and not self.out:
                self.fed = True
                self.out += (
                    b"I (30720) nfc: reader detected (proto=0x04 mode=0x80)\r\n"
                    b"D (30729) nci: RX<< [16]: 00 00\r\n"
                )
            return super().read(n)

    with NuculaConsole(serial_factory=Tag) as con:
        hits = con.watch(0.5, ("reader detected",))
    assert hits == ["I (30720) nfc: reader detected (proto=0x04 mode=0x80)"]


def test_missing_prompt_is_a_console_error_not_a_hang():
    class Silent(FakeSerial):
        def open(self):
            self.out = b""  # nothing answers

    try:
        NuculaConsole(serial_factory=Silent, boot_timeout=0.3).open()
    except ConsoleError as e:
        assert "no nucula> prompt" in str(e)
    else:
        raise AssertionError("expected ConsoleError")


def test_prompt_followed_by_async_log_in_the_same_chunk_still_answers():
    """Seen live 2026-12-26: `log i` raised the level and the PN7160 init lines
    trailed the prompt in one read; waiting for the prompt to be the LAST bytes
    timed out although the command had answered."""
    class Trailing(FakeSerial):
        def write(self, b: bytes) -> int:
            n = super().write(b)
            self.out += b"I (2734) main_task: Returned from app_main()\r\nW (9) wifi: x\r\n"
            return n

    with NuculaConsole(serial_factory=Trailing) as con:
        assert con.cmd("log i", timeout=3) == "log level 'i' set for *"
        assert con.cmd("status", timeout=3).startswith("wifi:")
