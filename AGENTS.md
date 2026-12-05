# cashu-nfc-matrix — agent onboarding

Private Amperstrand project: NFC interop matrix of cashu wallets (Android,
adb-driven on the bench S20) against nucula firmware (and later each
other). Test INFRASTRUCTURE project — we assert on other wallets'
behavior, we never modify them.

## CI does not run automatically (owner decision, 2026-12-04)

There are **no self-hosted runners** (`bench`, `legion-vm` were removed) and `hil.yml`
is disabled. Tests that need the bench are run **by hand**, from a bench session. Do
not restart, re-register, repair or re-enable a runner or that workflow — not to fix a
red run, not to get a nightly green. Any CI that ever runs on our hardware again must
be **manually approved AND manually triggered**. GitHub-hosted workflows are unchanged.

## The phone is the peer

- The bench phone place (Samsung S20 FE, cashu.me v0.2.0 installed;
  place name and adb serial live in the internal bench registry). Phone↔nucula NFC flows do NOT involve the ACR1252U —
  its CCID-write wedge rules (see nucula AGENTS.md) apply only when a
  suite explicitly drives the ACR. If a suite ever does: ONE CE scenario
  per power cycle, full stop.
- cashu.me sets FLAG_SECURE: screenshots are black — drive via
  `uiautomator dump` + text-bounds taps (helper pattern lives
  in the internal bench toolbox).
- Token hand-off to the phone: bench-served browser-link page on :8077
  (ufw open from bench LAN). `adb input text` / `am start -d` TRUNCATE
  ~400-char tokens — never use them for tokens.
- Mint: bench micronuts-mint, or `testnut.cashu.space` — never
  `.cashu.exchange` (stale keysets decode as 0).
- Every wallet app installed on the phone gets its own driver module +
  its own seed profile; never reuse the cashu.me bench wallet's funds
  for other wallets' tests without a fresh faucet mint.

## Bench discipline

- All hardware through labgrid (address in the internal bench registry); acquire/
  release per suite; AB-BA bench-lock protocol shared with bolty-rs /
  micronuts / nucula lanes (flock before place, never reversed).
- Anything you did not start is not yours to kill.
- Hardware state changes end with a conwrt-lab registry commit.

## Git / PRs

- Amperstrand org ONLY. This repo is NOT a fork — but keep the habit:
  always `gh pr create -R Amperstrand/cashu-nfc-matrix --head <branch>`;
  never bare-create. No external-project interaction (wallet upstreams
  included: we test them, we don't post to them) without per-item owner
  signoff of a shown draft.
- Squash merges with evidence bodies; re-check mergeable after each.
