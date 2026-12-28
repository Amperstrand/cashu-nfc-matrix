"""The read-only ACR relay, its client, and the console's port resolution — no hardware.

``python3 -m pytest tools/labgrid/tests -q``
"""
from __future__ import annotations

import importlib.util
import os
import socket
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(TOOLS))

ACR = "ACS ACR1252 Dual Reader [ACR1252 Dual Reader PICC] 01 00"


@pytest.fixture(scope="module")
def relay_mod():
    spec = importlib.util.spec_from_file_location("lg_acr_relay", os.path.join(TOOLS, "acr_relay.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def backend_mod():
    spec = importlib.util.spec_from_file_location("acr_backend", os.path.join(ROOT, "bench", "acr_backend.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeScard:
    """The SCard* call shapes of smartcard.scard, recording what reached the reader."""

    def __init__(self):
        self.events: list[tuple] = []

    def SCardEstablishContext(self, scope):
        return 0, 7

    def SCardListReaders(self, ctx, groups):
        return 0, [ACR, "Virtual PCD 00 00"]

    def SCardConnect(self, ctx, name, share, protos):
        self.events.append(("connect", name))
        return (0, 42, 2) if "ACR" in name else (0x80100069, None, None)  # SCARD_E_NO_READERS_AVAILABLE

    def SCardTransmit(self, h, proto, apdu):
        self.events.append(("transmit", bytes(apdu).hex()))
        if bytes(apdu)[1] == 0xB0:  # READ BINARY: the reader fails and hands back junk
            return 0x80100069, [0xDE] * 64
        return 0, list(b"\x90\x00")

    def SCardStatus(self, h):
        return 0, ACR, 4, 2, list(b"\x3b\x8f")

    def SCardDisconnect(self, h, action):
        self.events.append(("disconnect", h))

    def SCardReleaseContext(self, ctx):
        self.events.append(("release", ctx))


def test_policy_is_read_only(relay_mod):
    d = relay_mod.decide
    assert d(bytes.fromhex("00a4000007d276000085010100")) is None  # SELECT NDEF app
    assert d(bytes.fromhex("00b0000002")) is None                  # READ BINARY NLEN
    assert d(bytes.fromhex("00c0000000")) is None                  # GET RESPONSE
    assert "UPDATE BINARY" in d(bytes.fromhex("00d600000201ff"))
    assert "WRITE BINARY" in d(bytes.fromhex("00d0000004deadbeef"))
    assert "VERIFY" in d(bytes.fromhex("0020000000"))
    assert "CLA 0xff" in d(bytes.fromhex("ffd000000100"))          # ACR storage write
    assert "CLA 0xd4" in d(bytes.fromhex("d400000000"))            # PN7160 pass-through
    assert "malformed" in d(bytes.fromhex("00a4"))
    assert d(bytes.fromhex("00d600000201ff"), frozenset({0xD6})) is None  # an explicit widening


@pytest.fixture
def server(relay_mod):
    fake = FakeScard()
    got = {}

    def run():
        relay_mod.serve("127.0.0.1:0", fake, idle=2.0, quiet=True,
                        ready=lambda srv: got.setdefault("srv", srv))

    th = threading.Thread(target=run, daemon=True)
    th.start()
    for _ in range(300):
        if "srv" in got:
            break
        time.sleep(0.01)
    assert "srv" in got, "the relay never bound its port"
    yield f"127.0.0.1:{got['srv'].server_address[1]}", fake
    got["srv"].shutdown()
    th.join(5)
    assert not th.is_alive(), "the relay did not stop"


def test_a_session_reads_and_refuses(relay_mod, backend_mod, server):
    addr, fake = server
    sc = backend_mod.RelaySCard(addr)
    rc, ctx = sc.SCardEstablishContext(backend_mod.SCARD_SCOPE_USER)
    rc, readers = sc.SCardListReaders(ctx, [])
    assert rc == 0 and ACR in readers
    hr, h, proto = sc.SCardConnect(ctx, ACR, backend_mod.SCARD_SHARE_SHARED,
                                   backend_mod.SCARD_PROTOCOL_T0 | backend_mod.SCARD_PROTOCOL_T1)
    assert (hr, h) == (0, 1)
    assert bytes(sc.SCardStatus(h)[4]) == b"\x3b\x8f"
    hr, data = sc.SCardTransmit(h, proto, [0x00, 0xA4, 0x00, 0x0C, 0x02, 0xE1, 0x03])
    assert hr == 0 and bytes(data) == b"\x90\x00"
    with pytest.raises(backend_mod.RelayRefused, match="UPDATE BINARY"):
        sc.SCardTransmit(h, proto, [0x00, 0xD6, 0x00, 0x00, 0x02, 0x01, 0xFF])
    with pytest.raises(backend_mod.RelayRefused, match="CLA 0xff"):
        sc.SCardTransmit(h, proto, [0xFF, 0xD0, 0x00, 0x00, 0x01, 0x00])
    hr, data = sc.SCardTransmit(h, proto, [0x00, 0xB0, 0x00, 0x00, 0x02])  # a failed read
    assert hr == 0x80100069 and data is None  # carries no junk
    sc.SCardDisconnect(h, 0)
    sc.SCardReleaseContext(ctx)
    # only the two reads reached the reader
    assert [e for e in fake.events if e[0] == "transmit"] == [
        ("transmit", "00a4000c02e103"), ("transmit", "00b0000002")]
    assert ("disconnect", 42) in fake.events and ("release", 7) in fake.events


def test_one_session_at_a_time(relay_mod, backend_mod, server):
    addr, _ = server
    first = backend_mod.RelaySCard(addr)
    first.SCardEstablishContext(0)
    second = backend_mod.RelaySCard(addr)
    with pytest.raises(backend_mod.RelayRefused, match="busy"):
        second.SCardListReaders(0, [])
    second.close()
    first.close()
    time.sleep(0.3)
    third = backend_mod.RelaySCard(addr)  # the dropped session was cleaned up
    assert ACR in third.SCardListReaders(0, [])[1]
    third.close()


def test_a_dropped_connection_releases_the_card(relay_mod, backend_mod, server):
    addr, fake = server
    sc = backend_mod.RelaySCard(addr)
    sc.SCardEstablishContext(0)
    assert sc.SCardConnect(0, ACR, 2, 3)[0] == 0
    sc.close()  # no disconnect: the client vanished
    for _ in range(100):
        if ("disconnect", 42) in fake.events:
            break
        time.sleep(0.01)
    assert ("disconnect", 42) in fake.events


def test_backend_choice(backend_mod, monkeypatch):
    monkeypatch.delenv(backend_mod.ENV, raising=False)
    sc = backend_mod.get_backend()
    assert sc.__name__ == "smartcard.scard"
    monkeypatch.setenv(backend_mod.ENV, "127.0.0.1:1")
    with pytest.raises(OSError):
        backend_mod.get_backend()  # nothing listens there: the choice is made, not hidden


# ------------------------------------------------------------------ console port


@pytest.fixture(scope="module")
def console_mod():
    spec = importlib.util.spec_from_file_location("lg_nucula_console", os.path.join(ROOT, "bench", "nucula_console.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_console_port_argument_then_env_then_bench_path(console_mod, monkeypatch):
    monkeypatch.delenv(console_mod.ENV_PORT, raising=False)
    assert console_mod.resolve_port() == console_mod.BY_ID
    monkeypatch.setenv(console_mod.ENV_PORT, "rfc2217://192.0.2.10:40001")
    assert console_mod.resolve_port() == "rfc2217://192.0.2.10:40001"
    assert console_mod.resolve_port("/dev/ttyACM9") == "/dev/ttyACM9"
    assert console_mod.NuculaConsole().port == "rfc2217://192.0.2.10:40001"
    assert console_mod.NuculaConsole(port=None).port == "rfc2217://192.0.2.10:40001"


def test_a_url_port_is_built_by_pyserial(console_mod, monkeypatch):
    pytest.importorskip("serial")
    calls = []

    class FakeURLSerial:
        def read(self, n):
            return b"nucula> "

        def close(self):
            calls.append("close")

    def fake_for_url(url, **kw):
        calls.append((url, kw))
        s = FakeURLSerial()
        s.dtr = s.rts = None
        s.open = lambda: calls.append("open")
        return s

    monkeypatch.setattr(console_mod.serial, "serial_for_url", fake_for_url)
    monkeypatch.setenv(console_mod.ENV_PORT, "rfc2217://192.0.2.10:40001")
    con = console_mod.NuculaConsole()
    con.open()
    assert calls[0] == ("rfc2217://192.0.2.10:40001",
                        {"baudrate": 115200, "timeout": 0.05, "do_not_open": True})
    assert "open" in calls
    con.close()
    assert calls[-1] == "close"


# ------------------------------------------------------------------ labgrid env -> variables


@pytest.fixture(scope="module")
def apply_env_mod():
    spec = importlib.util.spec_from_file_location("lg_apply_env", os.path.join(TOOLS, "apply_env.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ENV_YAML = """targets:
  nfc-bench:
    resources:
    - NetworkService:
        address: 192.0.2.10
        port: 20411
        username: nucula-console
    - NetworkService:
        address: 192.0.2.10
        port: 20410
        username: acr-relay
"""


def test_env_yaml_becomes_the_two_variables(apply_env_mod):
    got = apply_env_mod.from_env_yaml(ENV_YAML)
    assert got == {"NUCULA_CONSOLE_PORT": "socket://192.0.2.10:20411", "ACR_RELAY": "192.0.2.10:20410"}
    served = ENV_YAML.replace("NetworkService:\n        address: 192.0.2.10\n        port: 20411\n        username: nucula-console",
                              "NetworkSerialPort:\n        host: 192.0.2.10\n        port: 40001\n        speed: 115200")
    got = apply_env_mod.from_env_yaml(served)
    assert got["NUCULA_CONSOLE_PORT"] == "rfc2217://192.0.2.10:40001" and got["ACR_RELAY"] == "192.0.2.10:20410"


def test_a_place_without_both_boards_is_named_not_guessed(apply_env_mod):
    half = ENV_YAML.split("    - NetworkService:\n        address: 192.0.2.10\n        port: 20410")[0]
    assert apply_env_mod.from_env_yaml(half) == {"NUCULA_CONSOLE_PORT": "socket://192.0.2.10:20411"}
    import subprocess
    import sys

    r = subprocess.run([sys.executable, os.path.join(TOOLS, "apply_env.py")], input=half,
                       capture_output=True, text=True)
    assert r.returncode == 3 and "ACR_RELAY" in r.stderr          # names what is missing
    assert "export NUCULA_CONSOLE_PORT=socket://192.0.2.10:20411" in r.stdout


# ------------------------------------------------------------------ the console relay


@pytest.fixture(scope="module")
def serial_relay_mod():
    pytest.importorskip("serial")
    spec = importlib.util.spec_from_file_location("lg_serial_relay", os.path.join(TOOLS, "serial_relay.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeSerial:
    """What pump() needs of a pyserial port: a fileno for select, read, write, flush."""

    def __init__(self, board_side):
        self.board = board_side
        self.board.settimeout(0.2)

    def fileno(self):
        return self.board.fileno()

    def write(self, data):
        self.board.sendall(data)

    def flush(self):
        pass

    def read(self, n):
        try:
            return self.board.recv(n)
        except (socket.timeout, TimeoutError):
            return b""


def test_serial_relay_pumps_both_ways(serial_relay_mod):
    a, b = socket.socketpair()              # a = the client (a VM's pyserial socket://)
    port, board = socket.socketpair()       # port = the relay's serial port, board = the device
    a.settimeout(2)
    ser = FakeSerial(port)

    def device():
        buf = b""
        while b"status\n" not in buf:
            buf += board.recv(1024)
        board.sendall(b"nfc: idle\r\nnucula> ")

    t = threading.Thread(target=device)
    t.start()
    why = []

    def run():
        why.append(serial_relay_mod.pump(b, ser, lambda m: None))

    th = threading.Thread(target=run, daemon=True)
    th.start()
    a.sendall(b"status\n")
    got = b""
    while b"nucula> " not in got:
        got += a.recv(1024)
    a.close()                                # the client goes away: the relay ends the session
    th.join(5)
    t.join(5)
    assert got == b"nfc: idle\r\nnucula> "
    assert why == ["client closed"]
    for x in (b, port, board):
        x.close()


def test_serial_relay_absent_port_and_busy(serial_relay_mod):
    pytest.importorskip("serial")
    got = {}
    done = threading.Event()

    def run():
        serial_relay_mod.serve("127.0.0.1:0", "/dev/serial/by-id/usb-Espressif_absent", 115200, quiet=True,
                               ready=lambda srv: got.setdefault("port", srv.server_address[1]))

    th = threading.Thread(target=run, daemon=True)
    th.start()
    for _ in range(300):
        if "port" in got:
            break
        time.sleep(0.01)
    assert "port" in got
    c = socket.create_connection(("127.0.0.1", got["port"]), timeout=5)
    assert c.recv(200).startswith(b"serial-relay: port /dev/serial/by-id/usb-Espressif_absent is not present")
    c2 = socket.create_connection(("127.0.0.1", got["port"]), timeout=5)  # while the first is held open
    assert c2.recv(200).startswith(b"serial-relay: busy")
    c2.close()
    c.close()
