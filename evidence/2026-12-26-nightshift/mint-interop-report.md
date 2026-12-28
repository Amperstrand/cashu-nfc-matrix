# micronuts mint interop — evidence report (2026-12-26, worker for session #309)

`ops-checkin check` run first (read-only, no session started). Nothing committed,
pushed or filed; `/storage/src` only read. Per-cell commands and raw outputs:
`/tmp/opencode/nightshift-notes/mint-interop-appendix.md`; evidence in
`/tmp/opencode/nightshift-notes/mint/evidence/`; build logs `…/mint/build-*.log`.

## Environment

- Clone `/tmp/opencode/nightshift/mint/micronuts`, `main` @ `cb4c02f83ce9fc0fa6c94dd8a77bc3858c9e46cd`, clean; cargo 1.99.0. `cargo build -p micronuts-mint --bin mint_server` (30.5 s) then `cargo build -p micronuts-audit-adapter` (10.5 s), separately. Binaries copied to `/tmp/opencode/nightshift/mint/bin/` (sha256 `405f6d7b…2119`, `ae178a76…eb8fc`) so no other session's rebuild swaps them.
- Unit `micronuts-nightshift-mint.service` (user, transient, `Restart=on-failure`, up since 23:25:00 CET), env `MICRONUTS_ADAPTER_BIND=0.0.0.0 MICRONUTS_ADAPTER_PORT=3338 MICRONUTS_MINT_BIN=…/bin/mint_server`; no state file (in-memory), no upstream (FakeWallet). **Stop:** `systemctl --user stop micronuts-nightshift-mint`. Left RUNNING.
- Mint: keyset `0022e025867793d1` (NUT-02 **V1** id `00`+7 bytes; re-derived, matches), unit `sat`, amounts 1…128, `input_fee_ppk` 0. `/v1/info`: "Micronuts Demo Mint", `micronuts-mint/0.1.0`, nuts advertised 3, 4 (bolt11/sat), 5 (bolt11/sat), 6, 7, 9, 10, 11, 19, 20, 29; not 8, 12, 14. Paths: `/v1/info`, `/v1/keys[/{id}]`, `/v1/keysets`, `/v1/mint/quote/bolt11[/check|/{id}]`, `/v1/mint/bolt11[/batch]`, `/v1/swap`, `/v1/melt/quote/bolt11[/{id}]`, `/v1/melt/bolt11`, `/v1/checkstate`, `/v1/restore`; `/v1/mint/keys`, `/v1/mint/info`, `/info`, `/v1/ws` → 404.
- Reachable at `http://192.168.13.221:3338` (200) and from `ai-legion` (`ssh -o BatchMode=yes ai-legion 'curl -s -m 5 http://192.168.13.221:3338/v1/info'` → 200, as root).
- Wallets: CDK `cdk-cli 0.18.9` (built from crates.io into `…/mint/cdk-install`, `--work-dir …/cdk-work`, `~/.cdk-cli` untouched); cashu-ts 4.7.2 (copy of `/storage/src/cashu-ts` @ `49891d41`, `npm ci` + build); nutshell `cashu 0.20.0` (CLI, isolated `CASHU_DIR=…/nutshell/home`); micronuts side: `micronuts-wallet` examples `print_live_token` (mint V4) and `receive_audit_token` (receive V3/V4 = decode → swap; MemoryStore) plus `micronuts-wallet-core` `verify_token`. Skipped: gonuts (not installed; repo path 404), cashu.me/eNuts/Minibits/Numo (Android/web), devices.

## Interop matrix (all against M)

| Step | CDK 0.18.9 | cashu-ts 4.7.2 | nutshell 0.20.0 | micronuts side |
|---|---|---|---|---|
| (1) keys/info | PASS | PASS | **FAIL** natively; PASS via shim¹ | PASS |
| (2) mint quote → PAID → proofs | PASS 64 sat | PASS 64 sat | **FAIL** natively (NUT-20); PASS via shim¹ | PASS 32 sat |
| (3) receive `mn-v4-21`, send on | PASS 64→85, sends V4 + V3 | PASS →85, W1→W2 21 | PASS via shim¹, "Received 21 sat" | — |
| (4) W→M: micronuts receives W's token | PASS V4 + V3 | PASS V4 | PASS V4 + V3 (shim URL) | — |
| (5) NUT-07 double receive | PASS: 400 `TOKENS_ALREADY_SPENT`, balance unchanged | PASS "tokens already spent", SPENT ×3 | PASS same error; `burn -a` clears | — |
| NUT-08 fee | 0, not exercised | 0 | 0 | 0 |
| NUT-09 restore | **FAIL** (shape) | **FAIL** non-empty; PASS empty | **FAIL** (shape) | — |
| NUT-12 DLEQ | valid (CDK verifies) | `hasValidDleq` true ×4; `requireSigDleq` not enforced | only with `--dleq` | proofs carry `dleq` |
| melt without upstream | 500 `PROTOCOL_ERROR` | same | same | — |
| V3 `cashuA` consume / produce | PASS / PASS | PASS / no | PASS / PASS | PASS / no |

¹ `tools/keys_shim.py` on 127.0.0.1:3340: adds the NUT-01 fields to `/v1/keys`, strips the NUT-20 lock. Test aid only; stopped at the end.

## Failures (exact texts in `evidence/failures.md`)

1. **`GET /v1/keys` omits `active`, `input_fee_ppk`, `final_expiry`.** nutshell: `1 validation error for KeysResponse keysets.0.active Field required`, then `AttributeError: 'NoneType' object has no attribute 'supports_websocket_mint_quote'`. NUT-01 `GetKeysResponse` lists all three → micronuts side (README documents the older 3-field shape). CDK and cashu-ts tolerate.
2. **`POST /v1/restore` returns `outputs[i]` as a hex string** (the `B_`), not a `BlindedMessage`. CDK: `invalid type: string "032ade…", expected struct BlindedMessage`; cashu-ts: `Unsupported amount input type`; nutshell: `15 validation errors for PostRestoreResponse: outputs.0 Input should be a valid dictionary or instance of BlindedMessage`. NUT-09 `PostRestoreResponse`: `"outputs": <Array[BlindedMessage]>` → micronuts side (`restore_response_to_json`). README shows a third shape and calls NUT-09 stateless; the mint does return stored signatures by `B_`.
3. **NUT-20 locked quote rejected for nutshell**: `400 QUOTE_SIGNATURE_INVALID "mint quote signature missing or invalid"`. nutshell signs `sha256(quote_id ‖ B_ hex…)`; micronuts verifies `b"Cashu_MintQuoteSig_v1" ‖ len32(quote) ‖ … ‖ len32(B_) ‖ B_`, the current legacy-NUT-20 "Message aggregation" (cashu-audit's `nut20_locked_quote_valid_signature_succeeds` passes against M) → nutshell 0.20.0 lags the spec text.
4. **NUT-06 info omits NUT-12** although every signature carries DLEQ. cashu-ts then skips verification even with `requireSigDleq` (gated on `isSupported(12)`). Legacy NUT-12 "Mint info setting" wants `{"12":{"supported":true}}` → micronuts side.
5. **Swap with an unknown keyset id is signed** (cashu-audit `errid_swap_unknown_keyset_code_12001`): outputs with `id "0000000000000000"` → HTTP 200, signature `id` = active keyset (`evidence/raw-09-swap-unknown-keyset.txt`). NUT-03 wants 12001 "keyset not known"; NUT-02: the mint "MUST NOT substitute another keyset". A wallet that checks the returned id rejects after its inputs are spent — fund-loss class. Same run: HTTP 200 for already-signed outputs (11003) and a quote in unit `eth` (11013); symbolic `code` strings instead of NUT-00 integers (`{"detail": <str>, "code": <int>}`); `MELT_ALREADY_PAID` instead of a cached replay; HTLC wrong-preimage error lacks detail.
6. **Melt without upstream**: a well-formed signed bolt11 → `500 PROTOCOL_ERROR "protocol error: invalid demo invoice amount"` (CDK: `Http transport error Some(500)`). M's own `lnbcdemo10sat1micronuts` quotes (amount 10, `fee_reserve` 0) but CDK rejects it locally: `Invalid bech32: parse failed`.
7. Informational: V1 keyset id is deprecated but accepted everywhere; no NUT-22 websocket (CDK: `Error connecting: NotSupported("HTTP error: 404 Not Found")`, falls back to polling); quotes are created `UNPAID` and turn `PAID` within ≤5 s (README: auto-PAID, ids `0000…01`; actual ids are UUIDv7).

**cashu-audit `run_matrix.py`** (copy of `/storage/src/cashu-audit/conformance` @ `a218276f671d1143f23677a4ee6fe530902ec2d2`): **116 passed, 10 failed, 7 skipped (133)**. The 7 NUT-00 error-identity failures, HTLC diagnosis, melt replay and change-output cap are itemised in `evidence/cashu-audit-matrix.md`.

## Tokens (`/tmp/opencode/nightshift-notes/mint/tokens/`)

UNSPENT, kept: `mn-v4-21.cashu` (V4, 974 B, mint `http://127.0.0.1:3338`), `mn-v3-21.cashu` (V3 by CDK, 1759 B, same URL). SPENT evidence: `mn-v4-21-to-{cdk,cashuts,cashuts-run1-spent-in-run2,cashuts-run2-spent,nutshell,nutshell-via-shim}`, `cdk-v4-21`, `cdk-v3-21{,-to-cashuts,-to-nutshell,-to-nutshell-via-shim}`, `cashuts-v4-21-{w1-to-w2,to-mn}`, `ns-v4-21-to-mn`, `ns-v3-21-to-mn`. Final states: `evidence/final-unspent-tokens.txt`, `evidence/tokens-nut07-states.txt`.

## nucula stickup token

Redeemed with **CDK 0.18.9**: `cdk-cli -w …/cdk-work receive --allow-untrusted "$(cat /tmp/opencode/nightshift-notes/nucula/stickup-tokens.txt)"` → `Received: 21`. **PASS.** Token: cashuB, 3 proofs 1+4+16, keyset `0022e025867793d1`, mint URL `http://192.168.13.221:3338`, DLEQ present; NUT-07 UNSPENT ×3 before, SPENT ×3 after. Balance 44 sat → 65 (new mint entry `http://192.168.13.221:3338` 21 sat). Exchanges: the adapter logs nothing per request (journal = 3 start-up lines); CDK debug: fetch mint metadata → `Preparing receive for 3 proofs` → `create_swap{active_keyset_id=0022e025867793d1, fee: 0}`. Second attempt: `Http transport error Some(400): {"code":"TOKENS_ALREADY_SPENT",…}`, exit 1, `Removing 3 pending proofs from receive`, balance still 65.

## tokens for the nucula (both UNSPENT, not spent by me)

- `tokens/FOR-NUCULA-v4.cashu` — V4 cashuB, one line, 982 B, 21 sat (16+4+1), mint `http://192.168.13.221:3338`, keyset `0022e025867793d1`. Micronuts `print_live_token` with `MINT_URL=http://192.168.13.221:3338`.
- `tokens/FOR-NUCULA-v3.cashu` — V3 cashuA, one line, 1771 B, 21 sat (16+4+1), same URL and keyset, `dleq` per proof. **CDK**: `cdk-cli send --amount 21 --v3 --mint-url http://192.168.13.221:3338`.

## Housekeeping

Shim unit stopped; only `micronuts-nightshift-mint` runs (no orphans). `ns-nightshift/`, `ns-*.log` under `…/mint/` are not this worker's. cashu-audit's built-in payer oracle (`ssh root@inr2.cashu.exchange … bark ln pay`) was invoked with M's non-bech32 dummy invoice strings only, so nothing could be paid.
