# RESULTS — nightshift 2026-12-26 (session #309), 22:44Z → 23:55Z

Unattended, no hands at the bench. Rules of the night: `AGENTS.md`, `docs/NIGHTSHIFT-RUNBOOK.md`.
Owner shorthand: "microbits" = micronuts (`docs/DEVICE-MATRIX.md` §Naming note).

## Outcome

| ask | result | evidence |
|---|---|---|
| enrol micronuts in ops | **delivered as two review-only PRs** (a merge into a default branch is the owner's): ledger + tool + CI job in [micronuts#197](https://github.com/Amperstrand/micronuts/pull/197) (`feat/line-ledger`, 29 tool tests OK, `line-ledger` CI job green), roadmap issue [micronuts#196](https://github.com/Amperstrand/micronuts/issues/196), adapter + tests + registry row in [amperstrand-ops#311](https://github.com/Amperstrand/amperstrand-ops/pull/311) (`micronuts/fleet-registry`; 16+23+19+7+27 tests OK, no pre-existing failures). micronuts was already in the fleet list, pin surface and portfolio; what it lacked was the line ledger. | PR bodies |
| test NFC between the S20 and the nucula | **not reached — two bench facts block it**: the board sits in nobody's RF field (probe: 0 reader activations in three presentations, no tag dispatch on the phone, ACR ATR unmoved), and the phone is PIN-locked since 22:13Z (my own doing, §Incident). | `geometry-probe-01.json`, `phone-facts.txt` |
| test Cashu of micronuts against the nucula | **the money path works over the console**: board on WiFi (192.168.13.230), `mint add` → keyset `0022e025867793d1` (8 keys, fee 0), `mint info` OK, `invoice 21` → quote auto-settled PAID, `claim` → **minted 21 sat (3 proofs, saved to flash)**, `stickup` → **one V4 cashuB token (960 chars), wallet back to 0**. The token's redemption by a second wallet is in the mint worker's report (`/tmp/opencode/nightshift-notes/mint-interop-report.md`), not yet read back by this session. | `/tmp/opencode/nightshift-notes/nucula/console-main-mint{1,2,3}.log`, `console-main-stickup1.log` |
| test micronuts against cashu wallets on the S20 | **not reached** (phone locked; its three wallets are in the disabled list anyway). Host-side cross-wallet matrix against the micronuts mint: mint worker's report, same path. | — |

## State left on the bench

- **nucula C3**: flashed `Amperstrand/nucula` `origin/main` `f6ebeabe` for the PCB (`NUCULA_BOARD_NUCULAPCB`), IDF v5.5.5, bootloader@0x0 + table@0x8000 + app@0x30000, all "hash of data verified"; NVS preserved. Previous image (boltcard-bench variant, 2026-12-13) saved as a full 4 MB dump in `/tmp/opencode/nightshift-notes/nucula/flash-dump-before.bin` (0600; /tmp is swept on this host — copy it if it is wanted). The board keeps mint `[0] http://192.168.13.221:3338` configured, balance 0.
- **micronuts mint**: running as the user unit `micronuts-nightshift-mint` on ai-legion-small, `0.0.0.0:3338`, in-memory (`systemctl --user stop micronuts-nightshift-mint` to stop; the mint worker may have left a `micronuts-nightshift-shim` on :3340 too). It is gone with the user session; tokens die with it.
- **phone S20 FE**: `ON_LOCKED` (PIN). Nothing else changed: no wallet enabled, no app touched; the boltcard HCE apps stay disabled, the camera package stays disabled (as found).
- **ACR1252**: read-only use; its emulated tag still holds the boltcard bench URL.
- **labgrid**: `nucula-c3` and `ref-acr1252-small` were held as `ai-legion-small/cashu-nfc-matrix#309~est=8h~nightshift-s20-nucula` and released at stop.

## Validation

- `python3 -m pytest suites/test_nucula_console_parse.py -q` → 8 passed (plain, scripted port).
- `python3 -m pytest suites/test_t6_nucula_wallet_console.py suites/test_t7_nucula_wallet_cashu.py --hil -v` → **5 passed, 5 skipped** in 101 s on the boltcard-bench image (T7 skipped: board offline). On the flashed image only the manual equivalent of T7 ran (above); **re-run T7 with `NUCULA_MINT_URL=http://192.168.13.221:3338`** and tighten its keyword-tolerant assertions to the real console shapes:
  - `invoice <amt> u=sat` prints `quote: <uuid>` and `amount: <n> sat` (the demo invoice is `lnbcdemo21sat…`, not a real bolt11);
  - the console echo can interleave byte-wise with ESP-IDF log lines (one garbage line seen: `8) http: GET http://192invoice 21 u=sat`) — a cosmetic firmware defect worth an issue in Amperstrand/nucula.

## Incident

`KEYCODE_SLEEP` + `KEYCODE_WAKEUP` at 22:13Z to re-arm Samsung's tag discovery, without reading `dumpsys lock_settings` first: the phone has a PIN (set 2026-11-11), so it locked. Bench rule: no PIN typed by tooling → only the owner unlocks it. #286 (optical HIL, uses a Chrome camera page on the same phone) was told at once. Runbook §2.1 carries the rule.

## Follow-ups (for the owner / next session)

> **2026-12-27, next window:** the phone was unlocked by hand and the A-side
> cells ran — see `evidence/2026-12-27-phone-nfc/RESULTS.md` (T0/T0b/T1/T2 on
> the unprivileged bench, cashu.me funded on testnut, minibits onboarding and
> reader-mode entry, the board speaking TLS to testnut, and the timed runner
> `bench/nucula_request_cell.py` for the phone-reads-nucula cells). Items 1 and
> 4 below are done; item 2 (lay the nucula on the phone's coil) is still the
> one physical action the NFC cells wait on.

1. **Unlock the phone by hand**, then `pm enable` the wallets a test needs (`com.cashu.me`, `com.minibits_wallet`, `com.electricdreams.numo` are in the disabled list) — and record what was enabled.
2. **Lay the nucula on the phone's coil**, then `python3 bench/nucula_geometry_probe.py --secs 45 --acr` until the verdict says `coupled_to: phone`; only then run the NFC cells (runbook §4).
3. Merge or re-scope micronuts#197 and amperstrand-ops#311; after merging, fetch `/root/src/micronuts` on the cron host so the dashboard row appears.
4. `suites/conftest.py:168-173` enables the two boltcard HCE apps unconditionally at teardown; make it restore the state it found.
5. The nucula CCID reader stack (`nucula-ccid-broker`, `pcscd-lane@nucula`) is stranded on ai-legion while the board's USB is on ai-legion-small: the "phone presents, board reads" cell needs it re-homed (root action, not done).
6. Wallet enable-state, token hand-off (`:8077` browser-link page) and minibits/eNuts drivers are still missing from this repo (unchanged from the last handoff).

## Host-side cross-wallet matrix against the micronuts mint (added 00:10Z, from the mint worker's report)

Full report with commands and outputs: `mint-interop-report.md`, `mint-interop-appendix.md` (this directory). Mint: `micronuts-audit-adapter` at `main` `cb4c02f`, in-memory, fee 0, `0.0.0.0:3338` on ai-legion-small.

| step | CDK 0.18.9 | cashu-ts 4.7.2 | nutshell 0.20.0 | micronuts side |
|---|---|---|---|---|
| keys / info | PASS | PASS | FAIL natively, PASS via shim¹ | PASS |
| mint | PASS | PASS | FAIL natively (NUT-20), PASS via shim¹ | PASS |
| receive a micronuts V4 token, send on | PASS | PASS | PASS via shim¹ | — |
| micronuts receives that wallet's token | PASS V4 + V3 | PASS V4 | PASS V4 + V3 | — |
| NUT-07 double receive | PASS (`TOKENS_ALREADY_SPENT`) | PASS (SPENT ×3) | PASS | — |
| NUT-12 DLEQ | valid | valid, not enforced | only with `--dleq` | proofs carry `dleq` |
| NUT-09 restore | FAIL | FAIL non-empty / PASS empty | FAIL | — |
| melt without an upstream | 500 | 500 | 500 | — |
| V3 cashuA consume / produce | PASS / PASS | PASS / no | PASS / PASS | PASS / no |

¹ a test proxy on :3340 that patched `/v1/keys` and stripped the NUT-20 lock; stopped afterwards. `cashu-audit run_matrix.py`: 116 passed, 10 failed, 7 skipped.

**nucula → CDK:** the board's `stickup` token (21 sat) redeemed with `cdk-cli receive` → `Received: 21`, balance 44 → 65, states UNSPENT → SPENT; a second receive → `400 TOKENS_ALREADY_SPENT`. **The nucula wallet and CDK interchange tokens through the micronuts mint in both encodings' common path (V4).**

Defects, all on the micronuts side unless noted (filed as Amperstrand/micronuts#198):

1. `/v1/keys` lacks `active`, `input_fee_ppk`, `final_expiry` (NUT-01) — nutshell fails at key loading.
2. `/v1/restore` returns `outputs[i]` as a hex string instead of a `BlindedMessage` (NUT-09) — every wallet fails.
3. A NUT-20 locked quote from nutshell 0.20.0 is refused (`400 QUOTE_SIGNATURE_INVALID`): the two sign different message formats.
4. Info omits NUT-12 although signatures carry DLEQ; cashu-ts therefore skips verification.
5. A swap naming an unknown keyset id is signed with the active keyset instead of error 12001; symbolic error codes instead of NUT-00 integers.
6. Melt without an upstream returns 500 for a valid bolt11; the mint's dummy invoice is not bech32.

Tokens left for the board to `receive` (UNSPENT, 21 sat each, die with the in-memory mint): `/tmp/opencode/nightshift-notes/mint/tokens/FOR-NUCULA-v4.cashu` (V4) and `FOR-NUCULA-v3.cashu` (V3, from CDK `send --v3`).
