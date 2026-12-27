#!/usr/bin/env python3
"""The ACR1252 from wherever a cell runs: the local pcscd, or the host's read-only relay.

On the bench host (ai-legion-small) the reader hangs on the local pcscd and
the cells call pyscard's ``SCard*`` functions.  In an ephemeral VM that
acquired the ``acr1252`` place the reader is on the labgrid *host* instead:
``ACR_RELAY=host:port`` — set by the runner from ``labgrid-client env`` for
the place's ``NetworkService`` — selects a client with the same call shapes,
backed by ``tools/labgrid/acr_relay.py`` on the host.  Without the variable
nothing changes: pyscard is used directly, by path, as before.

A relay *refusal* (an APDU outside the read-only policy) raises
``RelayRefused`` instead of pretending to be a reader error, so it shows up
in a cell's log as what it is.
"""
from __future__ import annotations

import json
import os
import socket

try:
    from smartcard.scard import (SCARD_PROTOCOL_T0, SCARD_PROTOCOL_T1,  # noqa: F401
                                 SCARD_SCOPE_USER, SCARD_SHARE_SHARED, SCARD_S_SUCCESS)
except ImportError:  # the relay client needs no pyscard; the values are PC/SC's
    SCARD_PROTOCOL_T0, SCARD_PROTOCOL_T1 = 1, 2
    SCARD_SCOPE_USER, SCARD_SHARE_SHARED, SCARD_S_SUCCESS = 0, 2, 0

ENV = "ACR_RELAY"


class RelayRefused(RuntimeError):
    """The host's relay refused an APDU (read-only policy) or lost the reader."""


class RelaySCard:
    """Same call shapes as the ``smartcard.scard`` functions the cells use."""

    def __init__(self, address: str, timeout: float = 90.0):
        host, port = address.rsplit(":", 1)
        self.address = address
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        self.f = self.sock.makefile("rwb", buffering=0)
        self.handle: int | None = None

    def _call(self, **req) -> dict:
        """One request/reply.  A reply the relay itself refused (busy, policy,
        lost session) raises; a PC/SC failure comes back with its ``hr``."""
        self.f.write((json.dumps(req) + "\n").encode())
        line = self.f.readline()
        if not line:
            raise RelayRefused(f"the ACR relay at {self.address} closed the connection")
        r = json.loads(line)
        if not r.get("ok") and "hr" not in r:
            raise RelayRefused(r.get("error", "the relay refused"))
        return r

    def SCardEstablishContext(self, scope):
        return SCARD_S_SUCCESS, 0

    def SCardListReaders(self, ctx, groups):
        r = self._call(op="readers")
        return (r["hr"], []) if not r.get("ok") else (SCARD_S_SUCCESS, r["readers"])

    def SCardConnect(self, ctx, name, share, protos):
        r = self._call(op="connect", reader=name)
        if not r.get("ok"):
            return r["hr"], None, None
        self.handle = r["handle"]
        return SCARD_S_SUCCESS, r["handle"], r.get("protocol")

    def SCardTransmit(self, h, proto, apdu):
        r = self._call(op="transmit", handle=h, apdu=bytes(apdu).hex())
        if not r.get("ok"):
            return r["hr"], None
        return r.get("hr", SCARD_S_SUCCESS), list(bytes.fromhex(r.get("data") or ""))

    def SCardStatus(self, h):
        r = self._call(op="status", handle=h)
        if not r.get("ok"):
            return r["hr"], None, None, None, None
        return (SCARD_S_SUCCESS, "", r.get("state"), r.get("protocol"),
                list(bytes.fromhex(r.get("atr") or "")))

    def SCardDisconnect(self, h, action):
        if self.handle is not None:
            self.handle = None
            self._call(op="disconnect", handle=h)

    def SCardReleaseContext(self, ctx):
        self.close()

    def close(self) -> None:
        try:
            self.f.close()
        finally:
            self.sock.close()


def get_backend():
    """pyscard's module (the reader is local) or a ``RelaySCard`` (``ACR_RELAY`` is set)."""
    address = os.environ.get(ENV)
    if address:
        return RelaySCard(address)
    import smartcard.scard as scard

    return scard
