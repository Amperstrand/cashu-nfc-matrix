"""T6 — the nucula as a WALLET over its USB console (no reader in the field
needed), and the geometry verdict, as evidence.

What runs here needs only the board's console and the ``nucula-c3`` place: on
the bench host the USB-Serial/JTAG by-id path, elsewhere (a VM that acquired
the place from the host's labgrid) the rfc2217 URL in NUCULA_CONSOLE_PORT; it
never touches the phone's screen (the geometry probe reads the phone's logcat
and dumpsys, nothing else).

    python3 -m pytest suites/test_t6_nucula_wallet_console.py --hil -v

Results of 2026-12-26 (session #309, boltcard-bench nucula variant, IDF v5.5.5):
console up after 15 s, self-tests PASSED, hash_to_curve 3489 us/op,
blind_message 19879 us/op, verify_dleq 56764 us/op, geometry = nobody's field.
"""
from __future__ import annotations

import re

import pytest

from bench.nucula_console import NuculaConsole
from suites.conftest import NUCULA_PLACE, _need_hil, acquire_places, release_places


@pytest.fixture(scope="module")
def nucula(request, evidence_dir):
    _need_hil(request)
    held = acquire_places([NUCULA_PLACE], why="nucula wallet console")
    con = NuculaConsole()
    con.open()
    yield con
    (evidence_dir / "t6-nucula-console-raw.log").write_bytes(con.log)
    con.close()
    release_places(held)


def test_console_comes_up(nucula, evidence_dir):
    boot = nucula.boot_log.decode("utf-8", "replace")
    idf = re.search(r"ESP-IDF v[\w.\-]+", boot)
    table = [ln.split("boot: ", 1)[1] for ln in boot.splitlines() if re.search(r"boot:\s+\d nvs|boot:\s+\d factory", ln)]
    assert idf, boot[-300:]
    st = nucula.status()
    (evidence_dir / "t6-boot.txt").write_text(boot + "\n\nSTATUS\n" + repr(st) + "\n")
    assert st["nfc"] == "idle"
    assert "heap" in st


def test_selftests_pass(nucula):
    assert nucula.selftest().strip().endswith("self-tests PASSED")


def test_crypto_benchmarks_recorded(nucula, evidence_dir):
    nucula.cmd("log d", timeout=5)
    nucula.cmd("bench", timeout=90)
    log = nucula.log.decode("utf-8", "replace")
    rows = re.findall(r"(hash_to_curve|blind_message|verify_dleq)\s+x(\d+):\s+(\d+) us/op", log)
    nucula.cmd("log w", timeout=5)
    (evidence_dir / "t6-crypto-bench.txt").write_text(
        "\n".join(f"{n} x{c}: {us} us/op" for n, c, us in rows) + "\n"
    )
    assert {r[0] for r in rows} == {"hash_to_curve", "blind_message", "verify_dleq"}


def test_wallet_persistence_diagnostics_recorded(nucula, evidence_dir):
    out = "\n".join([nucula.cmd("wstat"), nucula.balance(), nucula.mint_list(), nucula.cmd("tasks")])
    (evidence_dir / "t6-wallet-state.txt").write_text(out + "\n")
    assert "saves=" in out


def test_geometry_verdict_recorded(nucula, evidence_dir):
    """A bench FACT, never a failure: the report says which reader (if any)
    the board's antenna sits in, for whoever runs the next cell.  Runs last:
    it needs the port, so the module's console is closed first (the probe
    re-opens it, which resets the board once)."""
    from bench.nucula_geometry_probe import run_probe

    nucula.close()
    rep, _rc = run_probe(secs=45.0, acr=False, phone=True)
    (evidence_dir / "t6-geometry.json").write_text(str(rep))
    v = rep["verdict"]
    assert v["coupled_to"] in ("phone", "acr1252", "both", "unknown", "none")
    assert "error" not in rep["board"], rep["board"].get("error")
