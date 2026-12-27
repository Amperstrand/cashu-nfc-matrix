#!/usr/bin/env python3
"""Field arbiter for the static 3-device NFC bench (ACR + nucula + phone).

Exactly one reader owns the RF field per test phase; the others are muted.
Muting is real (no RF), not just "not used":

- ACR1252  -> USB driver unbind (reversible; proven repeatedly on this bench)
- nucula   -> broker stop (PN7160 parks: idle AND deaf without host polls;
              restart DTR-resets the board -> fresh poll loop, which also
              heals the 'parked after pcscd churn' state)

Transitions restart pcscd (reader set changes) — serialized, ~10-15 s.

Usage (suite fixtures or CLI):
    from bench.field_arbiter import field
    with field("nucula"):
        ...  # only the nucula's field is live
CLI: field_arbiter.py nucula|acr|quiet|status
"""
from __future__ import annotations

import subprocess
import time

ACR_USB = "1-4"  # /sys/bus/usb/devices/1-4 = ACR1252 (verify with lsusb)
BENCH_LOCK = "/tmp/amperstrand-bench.lock"
STATE_FILE = "/tmp/nfc-field-owner"


def sh(cmd: list[str], input_s: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                          input=input_s)


def _sudo(cmd: list[str]) -> list[str]:
    """Elevate privileged ops when not root (CI runner = ubuntu, NOPASSWD)."""
    import os as _o
    return ["sudo", "-n"] + cmd if _o.geteuid() != 0 else cmd


def _acr_bind(on: bool) -> None:
    action = "bind" if on else "unbind"
    import usb.core as _u
    devs = list(_u.find(find_all=True, idVendor=0x072F, idProduct=0x1252)) or \
        list(_u.find(find_all=True, idVendor=0x072F))
    for d in devs:
        # resolve the CURRENT bus/port path — the ACR was replugged by the
        # owner (bus/port changed); a hardcoded ACR_USB goes stale forever
        pn = getattr(d, "port_numbers", None)
        path = f"{d.bus}-" + ".".join(str(p) for p in pn) if pn else f"{d.bus}-{d.address}"
        sh(_sudo(["tee", f"/sys/bus/usb/drivers/usb/{action}"]), input_s=path + "\n")


def _broker(on: bool) -> None:
    sh(_sudo(["systemctl", "start" if on else "stop", "nucula-ccid-broker"]))
    if on:
        import time as _t
        # the broker creates its PTY + /dev/nucula-ccid symlink milliseconds
        # after systemd reports active — restarting pcscd before the swap binds
        # the dead PTY and the FIRST card connect dies with RPC transport error
        # (soak cycle-0 class). Poll until the symlink matches the broker's
        # live pts.
        import subprocess as _sp
        import os as _o
        for _ in range(50):
            try:
                pid = _sp.run(["systemctl", "show", "nucula-ccid-broker",
                               "-p", "MainPID", "--value"],
                              capture_output=True, text=True).stdout.strip()
                fds = _o.listdir(f"/proc/{pid}/fd") if pid.isdigit() else []
                pts = {f"/dev/{_o.readlink(f'/proc/{pid}/fd/{f}')}"
                       for f in fds}
                link = _o.readlink("/dev/nucula-ccid") if _o.path.exists(
                    "/dev/nucula-ccid") else None
                if link and link in pts:
                    return
            except OSError:
                pass
            _t.sleep(0.1)


def _pcscd_ctl():
    """One `pcscd-ctl restart` through the shared disturbance-domain lock.
    True = restarted, False = refused, None = not reachable: it is root's
    tool on ai-legion (/root/.local/bin); as ubuntu on ai-legion-small the
    exec itself raises PermissionError (2026-12-27), which must not take the
    caller down."""
    try:
        r = sh(["/root/.local/bin/pcscd-ctl", "restart",
                "--project", "wallet-matrix", "--reason", "field-arbiter-grant"])
    except OSError:
        return None
    return r.returncode == 0


def _pcscd_restart() -> None:
    # tollgate-lab #15/#16: ALL pcscd restarts go through the shared
    # disturbance-domain lock (naked systemctl restarts cycled pcscd ~80x
    # in 3h bench-wide and dropped other lanes' readers)
    first = _pcscd_ctl()
    if first is not True:
        if first is False:
            time.sleep(20)
            if _pcscd_ctl():
                time.sleep(4)
                return
        try:
            sh(_sudo(["systemctl", "restart", "pcscd"]))
        except OSError:
            pass
    time.sleep(4)


def _readers() -> list[str]:
    try:
        from smartcard.System import readers

        return [str(r) for r in readers()]
    except Exception:
        return []


def status() -> str:
    rs = _readers()
    acr = any("ACR1252" in r and "PICC" in r for r in rs)
    nuc = any("Nucula CCID" in r for r in rs)
    owner = open(STATE_FILE).read().strip() if _exists(STATE_FILE) else "?"
    return f"owner={owner} acr_in_pcscd={acr} nucula_in_pcscd={nuc}"


def _exists(p: str) -> bool:
    try:
        open(p)
        return True
    except OSError:
        return False


def grant(owner: str) -> None:
    """owner: 'acr' | 'nucula' | 'm5stick' | 'quiet'.

    SINGLE-WRITER: the arbiter is host-global (USB binds, pcscd) — a CI run
    and a local run racing it corrupt each other's reader state (observed:
    first CI dispatch raced a local T5; labgrid place locks do not cover
    host-global effects). Exclusive lock, fail loudly on contention."""
    import fcntl as _f
    import os as _os

    lk = _os.open("/tmp/nfc-field-arbiter.lock", _os.O_RDWR | _os.O_CREAT, 0o666)
    try:
        _os.fchmod(lk, 0o666)
    except PermissionError:
        pass
    try:
        _f.flock(lk, _f.LOCK_EX | _f.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("field arbiter busy: another matrix driver owns the "
                         "host (CI run or local suite) — do not race it")
    try:
        _grant_locked(owner)
    finally:
        _os.close(lk)


def _grant_locked(owner: str) -> None:
    if owner == "acr":
        _acr_bind(True)
        _broker(False)
        # bench recipe (2026-10-24): a freshly-reset/replugged ACR sits
        # USB-UNCONFIGURED and pcscd's ccid silently skips it (no error,
        # reader just absent). Claim it first, THEN restart pcscd.
        try:
            import usb.core as _u
            for d in _u.find(find_all=True, idVendor=0x072F):
                d.set_configuration()
        except Exception:
            pass
        _pcscd_restart()
    elif owner == "nucula":
        _acr_bind(False)
        _broker(True)   # restart = board reset = fresh, unparked poll loop
        time.sleep(6)   # board settle before pcscd handshake
        _pcscd_restart()
    elif owner == "m5stick":
        _acr_bind(False)
        _broker(False)
        _pcscd_restart()
    elif owner == "quiet":
        _acr_bind(False)
        _broker(False)
        _pcscd_restart()
    else:
        raise ValueError(f"unknown owner {owner!r}")
    import os as _o
    import getpass as _gp
    # shared file first; a foreign-owner 0644 leftover (root<->runner) falls
    # back to a per-user file — the state is display-only, never gate on it
    for _p in (STATE_FILE, f"{STATE_FILE}-{_gp.getuser()}"):
        try:
            _fd = _o.open(_p, _o.O_RDWR | _o.O_CREAT | _o.O_TRUNC, 0o666)
            try:
                _o.fchmod(_fd, 0o666)
            except PermissionError:
                pass
            with _o.fdopen(_fd, "w") as f:
                f.write(owner)
            break
        except PermissionError:
            continue
    print(f"[field] granted -> {owner} ({status()})")


class field:
    """Context manager: `with field('nucula'):` — restores 'quiet' after."""

    def __init__(self, owner: str):
        self.owner = owner

    def __enter__(self):
        grant(self.owner)
        return self

    def __exit__(self, *exc):
        grant("quiet")
        return False


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "status":
        print(status())
    else:
        grant(sys.argv[1] if len(sys.argv) > 1 else "quiet")
