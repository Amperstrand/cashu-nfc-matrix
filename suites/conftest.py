"""Fixtures for the cashu NFC interop suites (bench: ai-legion labgrid lab).

--hil gates every hardware touch (ccid-firmware-rs idiom, mirrors nucula's
tests/hil/phone): plain `pytest` touches nothing; the bench runner and the
operator pass --hil explicitly.

Bench discipline encoded here:
- flock /tmp/amperstrand-bench.lock BEFORE labgrid acquire, never reversed
  (AB-BA protocol shared with every other lane on this host);
- which coordinator is LG_COORDINATOR (default ai-legion:20408): a machine
  that owns bench hardware runs its own labgrid instance, and the suites
  run unchanged against it from a VM;
- places are acquired per module and released on teardown;
- a busy bench (place held by another lane) is a LOUD SKIP, not a failure;
- the ACR1252 is READ-ONLY on this bench: the payer suite refuses it by
  construction (bench/payer.py guard) and no test ever emits UPDATE BINARY
  through the ACR.
"""
from __future__ import annotations

import datetime
import fcntl
import os
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
RESULTS_ROOT = REPO / "results"

BENCH_LOCK = "/tmp/amperstrand-bench.lock"

# Which labgrid: the bench coordinator, unless LG_COORDINATOR names another —
# an ephemeral machine's own instance (docs/PER-HOST-LABGRID.md).  It is the
# variable labgrid-client itself reads, so a runner sets it once.  Places keep
# their names on every bench (NUCULA_PLACE overrides the console place).
LG_COORDINATOR = os.environ.get("LG_COORDINATOR", "ai-legion:20408")
LABGRID = ["labgrid-client", "-x", LG_COORDINATOR]
NUCULA_PLACE = os.environ.get("NUCULA_PLACE", "nucula-c3")
# who may hold one of our places when a module starts: our own lane's accounts
SELF_HOLDS = [u for u in os.environ.get("LG_SELF_HOLDS", "ai-legion/root").split(",") if u]
# The ACR1252 seat is `ref-acr1252` on ai-legion and `ref-acr1252-small` on
# ai-legion-small (same coordinator): pick the bench with HIL_PLACE_ACR.
PLACE_ACR = os.environ.get("HIL_PLACE_ACR", "ref-acr1252")
# The two boltcard HCE apps answer the NDEF AID too; they are kept DISABLED on
# the bench phones (AppChooser conflict, bench/PROTOCOL.md).
BOLT_HCE_PKGS = ("com.amperstrand.boltcard.hce", "dev.boltcard.hce")


def _disabled_pkgs(serial: str) -> set[str]:
    out = sh(["adb", "-s", serial, "shell", "pm", "list", "packages", "-d"], timeout=30).stdout
    return {ln.split("package:", 1)[1].strip() for ln in out.splitlines() if "package:" in ln}


def sh(cmd: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def pytest_addoption(parser):
    parser.addoption("--hil", action="store_true", default=False,
                     help="drive real bench hardware (labgrid/adb/pcscd)")
    parser.addoption("--mint-url", action="store",
                     default="https://testnut.cashu.space",
                     help="mint the wallets use (fake-sat testnut default)")
    parser.addoption("--soak-cycles", action="store", type=int, default=5,
                     help="cycles for the soak suite (CI dispatch overrides)")
    parser.addoption("--token", action="store", default=None,
                     help="cashuA/B token string for the payer write test")


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "extended: extended-tier cell (weekly / on-reflash)")


def _need_hil(request) -> None:
    if not request.config.getoption("--hil"):
        pytest.skip("hardware gated: pass --hil on the bench runner")


class BenchLock:
    """flock holder around labgrid acquire (AB-BA discipline)."""

    def __init__(self):
        self.fd = None

    def __enter__(self):
        # 0o666: the CI runner (ubuntu) must also flock the shared file
        import os as _os
        fd = _os.open(BENCH_LOCK, _os.O_RDWR | _os.O_CREAT, 0o666)
        try:
            _os.fchmod(fd, 0o666)  # only the owner can; ok if EPERM
        except PermissionError:
            pass
        self.fd = os.fdopen(fd, "w")
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self.fd:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            self.fd.close()
        return False


def acquire_places(names: list[str], why: str, timeout_s: float = 120.0):
    """Acquire labgrid places flock-first. Returns holder list or skips loudly
    when the bench is busy with another lane."""
    held = []
    held_self = []
    deadline = time.monotonic() + timeout_s
    with BenchLock():
        for name in names:
            while True:
                r = sh(LABGRID + ["-p", name, "acquire"], timeout=timeout_s)
                if "already acquired" in (r.stdout + r.stderr):
                    # our own session's hold (parent pre-held for us)
                    held_self.append(name)
                    break
                if r.returncode == 0:
                    sh(LABGRID + ["-p", name, "set-comment",
                                  f"cashu-nfc-matrix hil ({why})"])
                    held.append(name)
                    break
                busy = "currently acquired" in (r.stdout + r.stderr)
                if busy:
                    # held by OUR OWN lane (parent/root holds for this
                    # session) = fine: treat as present, do not re-acquire,
                    # do not release at teardown
                    show = sh(LABGRID + ["-p", name, "show"], timeout=30).stdout
                    if any(u in show for u in SELF_HOLDS):
                        held_self.append(name)
                        break
                if not busy or time.monotonic() > deadline:
                    for h in held:
                        sh(LABGRID + ["-p", h, "release"])
                    who = sh(LABGRID + ["-p", name, "show"], timeout=30).stdout
                    pytest.skip(f"bench busy: {name} held\n{who[-400:]}")
                time.sleep(5)
    return held


def release_places(names: list[str]):
    with BenchLock():
        for name in names:
            sh(LABGRID + ["-p", name, "release"])


# ---------------------------------------------------------------- evidence


@pytest.fixture(scope="session")
def evidence_dir(request) -> Path:
    _need_hil(request)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    d = RESULTS_ROOT / f"hil-{stamp}"
    d.mkdir(parents=True, exist_ok=True)
    return d


@pytest.fixture(scope="session")
def rec(request, evidence_dir):
    """RunRecorder: film-style footage for the whole session (timeline +
    broker wire + logcat + stills + film.md). See bench/run_recorder.py."""
    from bench.run_recorder import RunRecorder

    r = RunRecorder(evidence_dir)
    r.start_default_followers()
    yield r
    failed = hasattr(request.session, "testsfailed") and request.session.testsfailed
    r.finish(summary=f"{'FAILURES PRESENT' if failed else 'all green'}; "
                     f"footage in {evidence_dir}")
    # keep a terminal still per policy (cheap, always) for the last state
    r.still("run-terminal")


# ---------------------------------------------------------------- places


@pytest.fixture(scope="module")
def phone_place(request):
    """phone-s20 for the whole module. Restores the two bench boltcard HCE
    apps on teardown (they are disabled during wallet tests to avoid NDEF-AID
    AppChooser conflicts — see bench/PROTOCOL.md)."""
    _need_hil(request)
    held = acquire_places(["phone-s20"], why="phone driving")
    from drivers import ui

    found_disabled = _disabled_pkgs(ui.DEFAULT_SERIAL)
    for pkg in BOLT_HCE_PKGS:
        sh(["adb", "-s", ui.DEFAULT_SERIAL, "shell", "pm", "disable-user",
            "--user", "0", pkg])
    yield ui.DEFAULT_SERIAL
    # Restore the state we FOUND. Until 2026-12-27 this re-enabled both
    # unconditionally, re-creating the NDEF-AID AppChooser conflict on the
    # bench that keeps them disabled (nightshift 2026-12-26 RESULTS, follow-up 4).
    for pkg in BOLT_HCE_PKGS:
        if pkg not in found_disabled:
            sh(["adb", "-s", ui.DEFAULT_SERIAL, "shell", "pm", "enable", pkg])
    release_places(held)


@pytest.fixture(scope="module")
def acr_place(request):
    """ref-acr1252 in reader mode. FIELD-ARBITRATED: for this module the ACR
    owns the RF field (nucula broker stopped — its PN7160 parks, idle+deaf).
    Heals a wedged ACR IFD with one pcscd restart."""
    _need_hil(request)
    held = acquire_places([PLACE_ACR], why="ACR field read")
    from bench.field_arbiter import grant

    grant("acr")
    # buzzer default OFF for automation (best-effort; see acr_peripherals.py)
    sh(["/usr/bin/python3", "-c",
        "import sys; sys.path.insert(0, '.'); "
        "from bench import acr_peripherals as ap; ap.set_buzzer(False)"],
       timeout=30)

    def acr_healthy() -> bool:
        try:
            from smartcard.System import readers

            r = [x for x in readers() if "ACR1252" in str(x) and "PICC" in str(x)][0]
            c = r.createConnection()
            try:
                c.connect()
            finally:
                c.disconnect()
            return True
        except Exception:
            return False

    if not acr_healthy():
        sh(["systemctl", "restart", "pcscd"])
        time.sleep(5)
    yield "ACS ACR1252"
    from bench.field_arbiter import grant as _g

    _g("quiet")
    release_places(held)


@pytest.fixture(scope="module")
def nucula_reader_place(request):
    """nucula-c3 console+broker. Teardown leaves broker+pcscd healthy."""
    _need_hil(request)
    held = acquire_places(["nucula-c3"], why="nucula as reader")
    # board settles -> broker -> pcscd restart (documented pickup order)
    sh(["systemctl", "restart", "nucula-ccid-broker"])
    time.sleep(6)
    sh(["systemctl", "restart", "pcscd"])
    time.sleep(5)
    yield "Nucula CCID"
    release_places(held)


# ---------------------------------------------------------------- wallets


@pytest.fixture(scope="module")
def cashu_me(phone_place):
    import sys

    sys.path.insert(0, str(REPO))
    from drivers.cashu_me import CashuMeDriver

    d = CashuMeDriver(phone_place)
    d.wake()
    d.launch()
    return d
