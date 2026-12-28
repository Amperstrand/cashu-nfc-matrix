# RESULTS — phone NFC window 2026-12-27 (session #309 worker), from 07:08Z

Bench `ai-legion-small`, user `ubuntu`, unprivileged. Rules: `AGENTS.md`,
`docs/NIGHTSHIFT-RUNBOOK.md`. Places `phone-s20`, `nucula-c3`,
`ref-acr1252-small` were held by the parent session for the whole window
(`flock /tmp/amperstrand-bench.lock` before every labgrid call; pytest under
tmux). This file is rewritten at each checkpoint; the last section says what
was left on the bench.

## Setup facts that changed what could run

| fact | evidence |
|---|---|
| `ubuntu` is in group `sudo` with `/etc/sudoers.d/ubuntu` present; the suites' `field_arbiter` calls `sudo -n tee /sys/bus/usb/drivers/usb/{bind,unbind}` and `sudo -n systemctl …`. Every pytest run here had `PATH=/tmp/opencode/nosudo:$PATH`, a `sudo` shim that refuses (exit 126), so no root action could happen. `pkcheck` denies unit management without a password. | this file |
| `bench/field_arbiter._pcscd_restart()` execs `/root/.local/bin/pcscd-ctl`; as `ubuntu` that raises `PermissionError` and took `acr_place` + T0b down on the first run. Fixed in 7ae00d9. | `pytest/t0-t0b-run1-permissionerror.log` |
| The suites name the ACR seat `ref-acr1252`; that place does not exist on the coordinator (`ref-acr1252-small` does). `HIL_PLACE_ACR=ref-acr1252-small` was exported for every run (7ae00d9). | `labgrid-client places` |
| `suites/conftest.py:phone_place` re-enabled both boltcard HCE apps on teardown; it now restores the state it finds (7ae00d9). They stayed disabled all window. | `pm list packages -d -3` before/after |
| `bench/mint_token.sh` needs `/opt/bench/nucula-rig/rig` (absent here) and T5's `bench_places` would acquire `m5stick` (a place #309 does not hold) → **T5 was not run**. | `ls /opt/bench/nucula-rig/rig` → No such file |
| The three wallets were in `pm list packages -d -3` with `enabled=4`. `cmd package resolve-activity` resolves their launcher in that state and `ui.launch_app()` + launch **enables** them. | `a2-cashume-launch.txt` |

## Cell table (status at the time of this revision — see the last section)

| cell | command | result | evidence |
|---|---|---|---|
| T0 place smoke (adb, wallet installed, unlocked+awake, ACR in pcscd, readers listed) | `pytest suites/test_t0_place_smoke.py --hil` | **5/5 PASS** (40 s with T0b) | `pytest/t0-t0b-run2.log` |
| T0b device-matrix grid | `pytest suites/test_t0b_device_matrix.py --hil` | PASS, but its `acr1252: present \| COUPLES (ATR 3b 81 80 01 80 80..)` is the ACR's **own emulated tag**; the test never arms a wallet, so it does not answer "is the phone on the ACR" | `results/hil-20261227-081434/device-matrix-grid.txt` |
| cashu.me launch enables the package | `CashuMeDriver(serial).wake(); .launch()` | **YES**: gone from the disabled list, `enabled=1`, wallet home at ₿0 "Testnut mint", "No Activity Yet" | `a2-cashume-launch.txt` |
| T1 cashu.me driver (1.0) | `pytest suites/test_t1_cashu_me_driver.py --hil` | **3 pass / 1 fail**: `test_balance_positive` → `bench wallet drained: 0` (fact, not regression); request lifecycle (arm + disarm) and needs-amount pass on 1.0 | `pytest/t1.log` |
| T2 cashu.me request over ACR (21, 64) + unarmed E104 | `pytest suites/test_t2_tap_read.py -k "cashu_me or unarmed" --hil` | **3 FAIL = the phone is not on the ACR antenna**: `CC drifted: 001720010000ff0406e10401000000` (ACR's own emulated tag CC, ATR `3b 81 80 01 80 80`), `E104 answered without armed request: 9000` (same tag) | `pytest/t2-cashume.log` |
| T2 numo request over ACR (run by accident: `-k ACR1252` matches `test_numo_request[ACR1252]`, not the cashu.me ids) | same | FAIL `CC drifted`: Numo 1.9 armed on its Charge(33) screen fine; the ACR read its own emulated tag. Numo was returned to disabled afterwards | `pytest/t2-kACR1252-numo.log`, `pytest/t2-numo-acr1252.json` |
| T5 payment round trip [ACR1252] | — | **not run** (rig absent, `m5stick` place; see setup facts) | — |
| cashu.me funding (no NFC): testnut tokens typed into the Receive sheet | `cashu -w nfc309 invoice 21/105/64` + `send` on the host; `CashuMeDriver.receive_token()` on the phone | **PASS ×5**: 21→20, 64→63, 32→31, 16→15, 8→7 (each token loses its 1-sat proof to the fee on receive). Balance ₿0 → **₿136 on Testnut**. `input text` carried 517–535 chars intact here (measured with a dummy first) | `a3-fund-cashume.txt`, `a3-input-text-length-test.txt` |
| cashu.me Send → Tap (payer entry) | `CashuMeDriver.open_send_tap()` | **PASS**: "Contactless — Hold the phone near an NFC payment tag." with `dumpsys nfc` `mEnableReader: true` (false on home) | `a5-cashume-send-explore.txt` |
| minibits 0.4.5 onboarding | `ui.launch_app('com.minibits_wallet')` + walk | **reaches a wallet**: intro pager → swipe left → Terms ("Last updated: 15th of October 2026" **renders**: the Terms fetch is no longer egress-blocked) → tick + "Got it, take me to the wallet" → 0 SAT, "Minibits mint", bottom bar, version-check banner. Onboarding registered `inlandcameo556@minibits.cash` | `a4-minibits-*.png/.xml`, `a4-minibits-walk.txt` |
| minibits NFC reader mode entry | bottom bar Scan → camera permission → "Scan QR code" | **`mEnableReader: true` on that screen only** (false on home). What it does with a tag: **not observed** (no tag in the field) | `a4-minibits-s9-scan.*`, `drivers/minibits.py` |
| board ↔ testnut over TLS (console) | `mint add https://testnut.cashu.space` | **works**: `/v1/keysets -> 200 in 2274 ms`, `/v1/keys -> 200 in 85 ms (7823 B)`, 3 keysets (sat `017bc604…`, fee 100 ppk); mint `[1]`; the *active* keyset became testnut's | `console-01-tls-testnut.{txt,log}` |
| geometry probes 07:12Z → (see last section) | `bench/nucula_geometry_probe.py --secs 30 --acr --json` every 5 min | **`none` every time**: the board sits in nobody's field (no `reader detected`, ACR ATR unmoved) | `probes/` |
| B1 URL over NDEF, phone as reader | `bench/nucula_request_cell.py --url …` | **blocked on geometry** (dry run without a tag behaves) | `cells/dry-url/` |
| B2 nucula requests, phone pays | `bench/nucula_request_cell.py --amount N` | **blocked on geometry** (dry run behaves; taught: `nfc request` right after boot answers `error: NFC not available` until `PN7160 ready`, ~5.5 s after the prompt) | `cells/dry-request-21/` |
| B3 phone presents, nucula reads | — | **blocked**: ccid-firmware-rs + `nucula-ccid-broker` + `pcscd-lane@nucula` live only on ai-legion | runbook §4 |

## Firmware notes for Amperstrand/nucula (not filed; owner's call)

1. `E (2710) esp-tls-mbedtls: esp_tls session context cannot be NULL` on the
   teardown path right after a *successful* HTTPS request (seen twice, once per
   boot, after `mint add`).
2. `nfc request <amt>` within ~5 s of the prompt answers
   `error: NFC not available` although the PN7160 is coming up and is ready
   3 s later; the log line `nfc: PN7160 ready` is the only signal.
3. Boot pulls the HTTPS keysets on every reset (2.4 s TLS) once an HTTPS mint
   is configured; fine for the bench, worth knowing for battery-powered use.

## False positive worth a rule

`probe-02-071819.json` says `coupled_to: phone` with `reader_in_field: false`:
the only logcat hit was `ViewRootImpl[numo]: dispatchDetachedFromWindow`
(pattern `dispatch`), produced by a wallet test running at the same time. Since
7ae00d9 the board's own `reader detected` line is the arbiter and the loop
keys on it (`rc 0`), never on logcat.
