#!/usr/bin/env python3
"""serial_relay.py — one serial port of this host behind a plain TCP relay (pyserial ``socket://``).

The console counterpart of ``acr_relay.py``: a labgrid ``NetworkService`` points
at it, and a VM that acquired the place opens ``socket://<address>:<port>``
with pyserial.  Nothing is passed through; the port is opened ON THIS HOST
exactly the way the bench host opens it (``bench/nucula_console.py``: DTR and
RTS cleared before the open, 115200 8N1), so the board sees the same reset and
the same boot as on ai-legion-small.

Why not labgrid's own serving of ``USBSerialPort`` (ser2net, RFC2217)?  It
needs ``ser2net`` on the host, opens a TCP port chosen at acquire time (a whole
range to allow through a firewall), and its modem-line acknowledgement could
not be verified on a real tty from the bench this was written on
(evidence/2026-12-27-hp-labgrid/rfc2217-pty-probe.txt).  This relay is one
process with one fixed port and no negotiation; it is the default here.  A
catalogue row can still say ``USBSerialPort`` to use labgrid's serving instead.

Session: one TCP connection at a time (a second one is answered ``busy`` and
closed).  The serial port is opened when the client connects and closed when
it goes — so an idle relay holds nothing, and a dropped VM cannot keep the
board reset.  When the port is not present the client receives one line
saying so, then the connection closes: a cell fails with the reason in its
boot tail instead of a silent timeout.  Bytes are never logged unless
``--log`` is given.
"""
from __future__ import annotations

import argparse
import os
import select
import socket
import socketserver
import sys
import threading
import time

try:
    import serial
except ImportError:  # pragma: no cover - the host has pyserial
    serial = None


def open_port(path: str, speed: int):
    """Open the port the way the bench does: DTR/RTS cleared before the open."""
    s = serial.Serial()
    s.port, s.baudrate = path, speed
    s.timeout, s.write_timeout = 0.05, 2.0
    s.dtr = False
    s.rts = False
    s.open()
    return s


def pump(sock: socket.socket, ser, log) -> str:
    """Move bytes both ways until the client is gone.  Returns why it ended."""
    sock.setblocking(False)
    while True:
        ready, _, _ = select.select([sock, ser], [], [], 1.0)
        if sock in ready:
            try:
                data = sock.recv(65536)
            except (BlockingIOError, InterruptedError):
                data = None  # readable after all was nothing; not a close
            except OSError:
                data = b""
            if data == b"":
                return "client closed"
            if data:
                ser.write(data)
                ser.flush()
        if ser in ready:
            data = ser.read(65536)
            if data:
                try:
                    sock.sendall(data)
                except OSError:
                    return "client closed"


class Session(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        srv = self.server
        if not srv.session_lock.acquire(blocking=False):
            self.request.sendall(b"serial-relay: busy, another session holds the port\n")
            return
        ser = None
        try:
            if not os.path.exists(srv.port_path):
                srv.log(f"refused: {srv.port_path} is not present")
                # hold the connection a moment so the reason reaches the client's boot tail
                self.request.sendall(f"serial-relay: port {srv.port_path} is not present\n".encode())
                time.sleep(3.0)
                return
            ser = open_port(srv.port_path, srv.speed)
            srv.log(f"session from {self.client_address[0]}: opened {srv.port_path} at {srv.speed}")
            self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            why = pump(self.request, ser, srv.log)
            srv.log(f"session ended ({why}); port closed")
        except Exception as e:  # noqa: BLE001 — reported, never crashes the relay
            srv.log(f"session error: {type(e).__name__}: {e}"[:300])
            try:
                self.request.sendall(f"serial-relay: {type(e).__name__}: {e}\n".encode()[:300])
            except OSError:
                pass
        finally:
            if ser is not None:
                try:
                    ser.close()
                except Exception:  # noqa: BLE001
                    pass
            srv.session_lock.release()


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr, port_path, speed, log):
        self.port_path, self.speed, self.log = port_path, speed, log
        self.session_lock = threading.Lock()
        super().__init__(addr, Session)



def serve(listen: str, port_path: str, speed: int, quiet: bool = False, log_file=None, ready=None) -> None:
    host, port = listen.rsplit(":", 1)
    fh = open(log_file, "a") if log_file else None

    def log(msg: str) -> None:
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}"
        if not quiet:
            print(line, file=sys.stderr, flush=True)
        if fh:
            fh.write(line + "\n")
            fh.flush()

    with Server((host, int(port)), port_path, speed, log) as srv:
        log(f"serial-relay listening on {listen} for {port_path} at {speed}n81 "
            f"({'present' if os.path.exists(port_path) else 'NOT present now'})")
        if ready:
            ready(srv)
        try:
            srv.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            pass
        finally:
            if fh:
                fh.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--listen", required=True, help="address:port (bind one address, never 0.0.0.0)")
    ap.add_argument("--port", required=True, help="the serial port on this host, by-id path preferred")
    ap.add_argument("--speed", type=int, default=115200)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--log", default=None, help="append one line per session here")
    a = ap.parse_args()
    if serial is None:
        print("pyserial is not importable here; install it in the relay's venv", file=sys.stderr)
        return 2
    serve(a.listen, a.port, a.speed, a.quiet, a.log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
