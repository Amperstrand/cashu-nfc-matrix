#!/usr/bin/env python3
"""acr_relay.py — this host's PC/SC reader behind a READ-ONLY TCP relay.

Runs on the machine that owns the reader (pyscard + pcscd there) and is the
service a labgrid ``NetworkService`` points at, so a VM that acquired the
place can talk to the reader without having it passed through.

Protocol: one JSON object per line, both ways, over one TCP connection.
A session is ``readers`` → ``connect`` → ``transmit``* → ``disconnect``.

  {"op":"readers"}                       -> {"ok":true,"readers":["ACS ACR1252 Dual Reader [ACR1252 Dual Reader PICC] 01 00", ...]}
  {"op":"connect","reader":"<name>"}     -> {"ok":true,"handle":1,"atr":"3b 8f ...","protocol":2}
  {"op":"transmit","handle":1,"apdu":"00a400"} -> {"ok":true,"hr":0,"data":"6f..."}  |  {"ok":false,"error":"refused: ..."}
  {"op":"status","handle":1}             -> {"ok":true,"state":...,"protocol":2,"atr":"..."}
  {"op":"disconnect","handle":1}         -> {"ok":true}

Policy — READ-ONLY, by construction: only card-facing ISO 7816 commands with
CLA 0x00 pass, and of those only SELECT (A4), READ BINARY (B0) and GET
RESPONSE (C0).  UPDATE/WRITE/ERASE BINARY, VERIFY, and every proprietary
CLA (the FF/D4/D5 reader commands that write the ACR1252's own emulated
memory — the CE-write wedge class in nucula AGENTS.md) are refused with a
reason and never reach the reader.  ``--allow INS[,INS]`` widens the list
on purpose and is logged at start.

Safety: one session at a time (a second connection gets ``busy``); a session
that is idle for ``--idle`` seconds is closed; the socket closes on any
malformed line.  APDUs are not logged unless ``--log FILE`` is given.
Bind to the address the labgrid clients reach (the VM bridge or the LAN),
never 0.0.0.0, and let the firewall admit only the VM subnet and the ops
hosts (docs/PER-HOST-LABGRID.md).
"""
from __future__ import annotations

import argparse
import json
import socket
import socketserver
import sys
import threading
import time

SCARD_SCOPE_USER = 0
SCARD_SHARE_SHARED = 2
SCARD_PROTOCOL_T0 = 1
SCARD_PROTOCOL_T1 = 2
SCARD_S_SUCCESS = 0
SCARD_LEAVE_CARD = 0

READ_ONLY_INS = {0xA4: "SELECT", 0xB0: "READ BINARY", 0xC0: "GET RESPONSE"}
REFUSED_INS = {
    0x20: "VERIFY", 0x46: "GENERATE AC", 0x82: "EXTERNAL AUTHENTICATE",
    0x88: "INTERNAL AUTHENTICATE", 0xD0: "WRITE BINARY", 0xD1: "ERASE BINARY",
    0xD2: "WRITE RECORD", 0xD6: "UPDATE BINARY", 0xDC: "UPDATE RECORD",
    0xE0: "WRITE RECORD", 0xE2: "APPEND RECORD", 0xFE: "TERMINATE CARD USAGE",
}


def decide(apdu: bytes, allow: frozenset[int] = frozenset()) -> str | None:
    """None when the APDU may pass; else the reason it is refused."""
    if len(apdu) < 4:
        return "malformed: shorter than an APDU header"
    cla, ins = apdu[0], apdu[1]
    if cla != 0x00:
        return (f"refused: CLA 0x{cla:02x} is not the card-facing 0x00 — reader-memory "
                f"and proprietary commands stay on the host")
    if ins in READ_ONLY_INS or ins in allow:
        return None
    return f"refused: {REFUSED_INS.get(ins, f'INS 0x{ins:02x}')} is not on the read-only relay's list"


class Relay:
    """The session logic over any object with the SCard* call shapes of
    ``smartcard.scard`` (the real module, or a fake in the tests)."""

    def __init__(self, scard, allow: frozenset[int] = frozenset(), log=None):
        self.scard = scard
        self.allow = allow
        self.log = log  # a callable(str) or None
        self.next_handle = 1
        self.handles: dict[int, tuple] = {}  # handle -> (ctx, hCard)

    def _say(self, msg: str) -> None:
        if self.log:
            self.log(msg)

    def call(self, req: dict) -> dict:
        op = req.get("op")
        fn = getattr(self, "op_" + str(op), None) if op else None
        if fn is None or not op.isidentifier():
            return {"ok": False, "error": f"unknown op {op!r}"}
        try:
            return fn(req)
        except Exception as e:  # noqa: BLE001 — one bad call ends, the relay stays
            return {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}

    def op_readers(self, req):
        rc, ctx = self.scard.SCardEstablishContext(SCARD_SCOPE_USER)
        if rc != SCARD_S_SUCCESS:
            return {"ok": False, "error": f"SCardEstablishContext rc={rc}", "hr": rc}
        try:
            rc, readers = self.scard.SCardListReaders(ctx, [])
        finally:
            self.scard.SCardReleaseContext(ctx)
        if rc != SCARD_S_SUCCESS:
            return {"ok": False, "error": f"SCardListReaders rc={rc}", "hr": rc}
        return {"ok": True, "readers": list(readers)}

    def op_connect(self, req):
        name = req.get("reader")
        if not name:
            return {"ok": False, "error": "connect needs the reader name from readers"}
        rc, ctx = self.scard.SCardEstablishContext(SCARD_SCOPE_USER)
        if rc != SCARD_S_SUCCESS:
            return {"ok": False, "error": f"SCardEstablishContext rc={rc}", "hr": rc}
        rc, h, proto = self.scard.SCardConnect(ctx, name, SCARD_SHARE_SHARED,
                                               SCARD_PROTOCOL_T0 | SCARD_PROTOCOL_T1)
        if rc != SCARD_S_SUCCESS:
            self.scard.SCardReleaseContext(ctx)
            return {"ok": False, "error": f"SCardConnect rc={rc} (no card in the field?)", "hr": rc}
        handle = self.next_handle
        self.next_handle += 1
        self.handles[handle] = (ctx, h)
        atr = self._atr(h)
        self._say(f"connect #{handle} {name!r} protocol {proto} ATR {atr}")
        return {"ok": True, "handle": handle, "protocol": proto, "atr": atr}

    def op_transmit(self, req):
        got = self.handles.get(req.get("handle"))
        if got is None:
            return {"ok": False, "error": "no such handle — connect first"}
        try:
            apdu = bytes.fromhex(req.get("apdu") or "")
        except ValueError:
            return {"ok": False, "error": "apdu is not hex"}
        why = decide(apdu, self.allow)
        if why:
            self._say(f"refused {apdu.hex()}: {why}")
            return {"ok": False, "error": why}
        _, h = got
        rc, data = self.scard.SCardTransmit(h, SCARD_PROTOCOL_T0 | SCARD_PROTOCOL_T1, list(apdu))
        # a failed SCardTransmit returns an uninitialised buffer (pyscard): no data then
        payload = bytes(data or []) if rc == SCARD_S_SUCCESS and data is not None else b""
        out = {"ok": rc == SCARD_S_SUCCESS, "hr": rc, "data": payload.hex()}
        self._say(f"transmit {apdu.hex()} -> hr={rc} {out['data'][:60]}")
        return out

    def op_status(self, req):
        got = self.handles.get(req.get("handle"))
        if got is None:
            return {"ok": False, "error": "no such handle — connect first"}
        rc, _name, state, proto, atr = self.scard.SCardStatus(got[1])
        return {"ok": rc == SCARD_S_SUCCESS, "hr": rc, "state": state, "protocol": proto,
                "atr": bytes(atr or []).hex()}

    def op_disconnect(self, req):
        got = self.handles.pop(req.get("handle"), None)
        if got is None:
            return {"ok": False, "error": "no such handle"}
        ctx, h = got
        self.scard.SCardDisconnect(h, SCARD_LEAVE_CARD)
        self.scard.SCardReleaseContext(ctx)
        self._say(f"disconnect #{req.get('handle')}")
        return {"ok": True}

    def close(self) -> None:
        for handle in list(self.handles):
            self.op_disconnect({"handle": handle})

    def _atr(self, h) -> str:
        try:
            return bytes(self.scard.SCardStatus(h)[4] or []).hex()
        except Exception:  # noqa: BLE001
            return ""


class Session(socketserver.StreamRequestHandler):
    """One TCP connection = one session.  A second connection that arrives
    while a session is open is answered ``busy`` and closed."""

    def handle(self) -> None:
        self.connection.settimeout(self.server.idle)
        if not self.server.session_lock.acquire(blocking=False):
            self.reply({"ok": False, "error": "busy: another session holds the relay"})
            return
        try:
            for line in self.rfile:
                try:
                    req = json.loads(line)
                except ValueError:
                    self.reply({"ok": False, "error": "not a JSON line"})
                    break
                if not isinstance(req, dict):
                    self.reply({"ok": False, "error": "not a JSON object"})
                    break
                self.reply(self.server.relay.call(req))
                if req.get("op") == "disconnect":
                    break
        except (TimeoutError, socket.timeout):
            self.reply({"ok": False, "error": f"idle for more than {self.server.idle:.0f}s: session closed"})
        finally:
            self.server.relay.close()  # a dropped connection never leaves a card claimed
            self.server.session_lock.release()

    def reply(self, obj: dict) -> None:
        try:
            self.wfile.write((json.dumps(obj) + "\n").encode())
            self.wfile.flush()
        except OSError:
            pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr, relay, idle):
        self.relay = relay
        self.idle = idle
        self.session_lock = threading.Lock()
        super().__init__(addr, Session)


def serve(listen: str, scard, allow=frozenset(), idle: float = 120.0, quiet: bool = False,
          log_file=None, ready=None) -> None:
    """Listen until interrupted.  ``ready(server)`` is called once the port is bound
    (the tests use it); ``scard`` is the object with the SCard* calls."""
    host, port = listen.rsplit(":", 1)
    log_fh = open(log_file, "a") if log_file else None

    def log(msg: str) -> None:
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}"
        if not quiet:
            print(line, file=sys.stderr, flush=True)
        if log_fh:
            log_fh.write(line + "\n")
            log_fh.flush()

    with Server((host, int(port)), Relay(scard, allow, log), idle) as srv:
        log(f"acr-relay listening on {listen}; read-only: CLA 00 with INS "
            f"{sorted(hex(i) for i in READ_ONLY_INS)} pass"
            + (f", widened by {sorted(hex(i) for i in allow)}" if allow else ""))
        if ready:
            ready(srv)
        try:
            srv.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            pass
        finally:
            if log_fh:
                log_fh.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--listen", default="127.0.0.1:20410", help="address:port (default 127.0.0.1:20410)")
    ap.add_argument("--allow", default="", help="extra INS bytes to pass, hex, comma-separated (widens read-only; logged)")
    ap.add_argument("--idle", type=float, default=120.0, help="close a session idle this long (s)")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--log", default=None, help="append one line per call here")
    a = ap.parse_args()
    try:
        from smartcard.scard import (SCARD_PROTOCOL_T0, SCARD_PROTOCOL_T1,  # noqa: F401
                                     SCARD_SCOPE_USER, SCARD_SHARE_SHARED, SCardConnect,
                                     SCardDisconnect, SCardEstablishContext, SCardListReaders,
                                     SCardReleaseContext, SCardStatus, SCardTransmit)
        import smartcard.scard as scard
    except ImportError as e:
        print(f"pyscard is not importable here ({e}); install it in the relay's venv", file=sys.stderr)
        return 2
    allow = frozenset(int(x, 16) for x in a.allow.split(",") if x.strip())
    serve(a.listen, scard, allow, a.idle, a.quiet, a.log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
