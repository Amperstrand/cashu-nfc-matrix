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

## Two benches since 2026-12-27

The bench is split. **On the HP's USB** (host `hp-tg01-01`), served by the HP's own
labgrid: the ACR1252U reader and the nucula C3 — the owner moved both there on
2026-12-27 (amperstrand-ops#309; the record is Amperstrand/conwrt-bench#229).
**Still on ai-legion-small**, exported to the ai-legion coordinator
(`192.168.13.208:20408`): the S20 FE (`phone-s20`), the F469 (`f469-specter-film`) and
the CardMan (`ref-cardman`). A suite that needs the ACR or the nucula runs on the HP;
a suite that needs the phone runs against the ai-legion coordinator; a cell that needs
both at once (phone ↔ nucula, T6/T7 and the ACR-paid cells) spans two coordinators and
does not run until the per-host design lands (Amperstrand/amperstrand-ops
`docs/PER-HOST-LABGRID.md`). Until then the places `nucula-c3`, `ccid-nucula` and
`ref-acr1252-small` on the ai-legion coordinator are **phantoms with a HARDWARE MOVED
comment: never acquire them.**

## Bench discipline

- All hardware through labgrid. **Commands take the coordinator from `LG_COORDINATOR`**
  (bare `labgrid-client`, never a typed `-x` address): once `ci/hp-labgrid` lands, that
  variable names the bench a command runs on — the HP's coordinator for the ACR and the
  nucula, the ai-legion one for the phone. Until that merge the suites' `LABGRID`
  constant (`suites/conftest.py`) still names `ai-legion:20408`, the only coordinator
  there is. Places and addresses live in Amperstrand/conwrt-bench (`registry/places.json`,
  `registry/devices/`).
- acquire/release per suite; AB-BA bench-lock protocol shared with bolty-rs /
  micronuts / nucula lanes (flock before place, never reversed).
- Anything you did not start is not yours to kill.
- Hardware state changes end with a conwrt-bench registry commit (conwrt-lab, which
  the earlier text named, is archived).

## Git / PRs

- Amperstrand org ONLY. This repo is NOT a fork — but keep the habit:
  always `gh pr create -R Amperstrand/cashu-nfc-matrix --head <branch>`;
  never bare-create. No external-project interaction (wallet upstreams
  included: we test them, we don't post to them) without per-item owner
  signoff of a shown draft.
- Squash merges with evidence bodies; re-check mergeable after each.
