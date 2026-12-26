"""T7 — Cashu between the nucula wallet and the bench mint, over the console.

The NFC leg is not exercised here: the token goes in and out over the USB
console (``receive`` / ``stickup``).  That is the money path the NFC leg rides
on (the payer writes a token into the tag, the firmware redeems it), tested
without a reader in the field.

    NUCULA_MINT_URL=http://192.168.13.221:3338 \
    python3 -m pytest suites/test_t7_nucula_wallet_cashu.py --hil -v

Environment:
    NUCULA_MINT_URL   bench mint the board adds first (default: micronuts
                      adapter on ai-legion-small; in-memory, zero fees)
    NUCULA_TOKEN_FILE optional: a token (cashuA/cashuB, one line) minted by
                      the host side for the board to receive

STATUS 2026-12-26: written unverified - the bench board was off WiFi (its
stored credentials match no AP in range), so every test below skipped on the
preflight.  The assertions are keyword-tolerant on purpose; tighten them on
the first online run and record the real console shapes in the evidence dir.
"""
from __future__ import annotations

import os
import re

import pytest

from suites.test_t6_nucula_wallet_console import nucula  # noqa: F401  (the module fixture, shared)

MINT = os.environ.get("NUCULA_MINT_URL", "http://192.168.13.221:3338")


@pytest.fixture(scope="module")
def online_nucula(nucula, evidence_dir):
    st = nucula.status()
    (evidence_dir / "t7-status.txt").write_text(repr(st) + "\n")
    if st.get("wifi", "").lower().startswith("disconnected"):
        pytest.skip("board offline: WiFi disconnected (stored credentials match no AP) - reflash with the lab AP")
    return nucula


def test_mint_add_list_remove(online_nucula, evidence_dir):
    con = online_nucula
    before = con.mint_list()
    add = con.mint_add(MINT)
    listed = con.mint_list()
    out = f"--- before\n{before}\n--- add {MINT}\n{add}\n--- list\n{listed}\n"
    (evidence_dir / "t7-mint.txt").write_text(out)
    assert MINT in listed or MINT.rstrip("/") in listed, out
    # leave the mint in place for the tests below; removal is the last test


def test_invoice_claim_and_balance(online_nucula, evidence_dir):
    con = online_nucula
    inv = con.invoice(21)
    out = f"--- invoice 21\n{inv}\n"
    quote = re.search(r"([0-9a-fA-F]{16,}|[A-Za-z0-9_\-]{20,})", inv.replace(MINT, ""))
    assert quote, out
    claim = con.claim(quote.group(1))
    bal = con.balance()
    out += f"--- claim {quote.group(1)}\n{claim}\n--- balance\n{bal}\n"
    (evidence_dir / "t7-invoice-claim.txt").write_text(out)
    assert re.search(r"\b21\b", bal), out


def test_receive_host_token(online_nucula, evidence_dir):
    path = os.environ.get("NUCULA_TOKEN_FILE")
    if not path or not os.path.exists(path):
        pytest.skip("NUCULA_TOKEN_FILE not set: no host token to receive")
    token = open(path).read().strip().splitlines()[-1]
    bal0 = online_nucula.balance()
    res = online_nucula.receive(token)
    bal1 = online_nucula.balance()
    (evidence_dir / "t7-receive.txt").write_text(f"--- balance before\n{bal0}\n--- receive ({len(token)} chars)\n{res}\n--- balance after\n{bal1}\n")
    assert "error" not in res.lower() or "received" in res.lower(), res


def test_stickup_drains_into_v4_tokens(online_nucula, evidence_dir):
    res = online_nucula.stickup()
    bal = online_nucula.balance()
    (evidence_dir / "t7-stickup.txt").write_text(f"--- stickup\n{res}\n--- balance\n{bal}\n")
    tokens = re.findall(r"cashuB[A-Za-z0-9_\-]+", res)
    if tokens:
        (evidence_dir / "t7-stickup-tokens.txt").write_text("\n".join(tokens) + "\n")
    # a wallet with zero balance has nothing to drain: that is a valid outcome
    assert tokens or re.search(r"nothing|empty|0 sat|no proofs|insufficient", res, re.I), res


def test_mint_remove_restores_state(online_nucula):
    con = online_nucula
    listed = con.mint_list()
    idx = re.search(r"\[(\d)\].*%s" % re.escape(MINT.rstrip("/")), listed)
    if idx:
        con.cmd(f"mint remove {idx.group(1)}", timeout=15)
    assert MINT not in con.mint_list()
