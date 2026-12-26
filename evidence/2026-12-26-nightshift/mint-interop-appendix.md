# mint-interop appendix — exact commands and key output lines (session #309 worker, 2026-12-26)

Evidence files live in `evidence/` next to this file. `M` = micronuts mint,
`http://127.0.0.1:3338` (LAN `http://192.168.13.221:3338`). All token files in
`tokens/`. Nothing here was pushed, committed or filed anywhere.

```
C=/tmp/opencode/nightshift-notes/mint/cdk-install/bin/cdk-cli
W=/tmp/opencode/nightshift-notes/mint/cdk-work
NS=/tmp/opencode/nightshift-notes/mint/tools/ns.sh      # cashu -t -y --host http://127.0.0.1:3340 -w nightshift1, CASHU_DIR=…/nutshell/home
MN=/tmp/opencode/nightshift/mint/bin                     # private copies of the built binaries
TK=/tmp/opencode/nightshift-notes/mint/tokens
```

Build (clone /tmp/opencode/nightshift/mint/micronuts @ cb4c02f83ce9fc0fa6c94dd8a77bc3858c9e46cd, cargo 1.99.0):
`cargo build -p micronuts-mint --bin mint_server` (30.5 s) then
`cargo build -p micronuts-audit-adapter` (10.5 s) — separately, as the repo notes.
Binaries copied out of the shared `~/.cargo-target` into `$MN/` so another
session's rebuild cannot swap them under the running unit.

Service:
```
systemd-run --user --unit=micronuts-nightshift-mint --property=Restart=on-failure \
  --setenv=MICRONUTS_ADAPTER_BIND=0.0.0.0 --setenv=MICRONUTS_ADAPTER_PORT=3338 \
  --setenv=MICRONUTS_MINT_BIN=$MN/mint_server $MN/micronuts-audit-adapter
systemctl --user stop micronuts-nightshift-mint      # how to stop it
```

## A. Raw HTTP (curl) — evidence `raw-*.txt`, `keys-127.json`, `info-127.json`

| Cell | Command | Result |
|---|---|---|
| keys | `curl -s M/v1/keys` | PASS — 1 keyset `0022e025867793d1`, unit sat, amounts 1,2,4,8,16,32,64,128; **no `active`/`input_fee_ppk`/`final_expiry`** |
| keysets | `curl -s M/v1/keysets` | PASS — `active:true, input_fee_ppk:0` |
| keys/{id} | `curl -s M/v1/keys/0022e025867793d1` | PASS (same keyset) |
| keys/{bogus} | `curl -s M/v1/keys/00bogus` | 404 `KEYSET_NOT_FOUND` |
| info | `curl -s M/v1/info` | PASS — name "Micronuts Demo Mint", version `micronuts-mint/0.1.0`, nuts 3,4,5,6,7,9,10,11,19,20,29 (no 8/12/14) |
| alt paths | `/v1/mint/keys`, `/v1/mint/info`, `/info`, `/v1/ws`, `/v1/checkspend` | all 404 (only `/v1/…` spec paths exist) |
| quote | `curl -X POST M/v1/mint/quote/bolt11 -d '{"amount":64,"unit":"sat"}'` | PASS — `state:"UNPAID", paid:false`, id UUIDv7 `01a2b478-…`, `request:"lnbcdemo64sat1micronuts"` |
| quote poll | `curl M/v1/mint/quote/bolt11/<id>` | PASS — `state:"PAID", amount_paid:64` (≤5 s later) |
| unknown quote | `curl M/v1/mint/quote/bolt11/nope` | 404 `QUOTE_NOT_FOUND` |
| mint | `POST M/v1/mint/bolt11 {"quote","outputs":[{"amount","id","B_"}]}` | PASS — `signatures[].C_` + `dleq{e,s}` (raw-05) |
| checkstate | `POST M/v1/checkstate {"Ys":[…]}` | PASS — `states[{Y,state,witness:null}]`; lowercase `ys` → 400 `BAD_REQUEST "Ys: missing or not an array (use capital Ys)"` |
| restore | `POST M/v1/restore {"outputs":[{"amount":1,"id":…,"B_":…}]}` (B_ signed before) | **FAIL (shape)** — `{"outputs":["030dad…"],"signatures":[{…}]}` |
| melt quote, signed bolt11 | `POST M/v1/melt/quote/bolt11 {"request":"lnbc100n1…","unit":"sat"}` | **500** `PROTOCOL_ERROR "protocol error: invalid demo invoice amount"` |
| melt quote, own dummy | `{"request":"lnbcdemo10sat1micronuts"}` | 200 `{"amount":10,"fee_reserve":0,"state":"UNPAID",…}` |
| LAN | `curl http://192.168.13.221:3338/v1/keys`, `/v1/info` | 200 / 200 |
| ai-legion | `ssh -o BatchMode=yes ai-legion 'curl -s -m 5 http://192.168.13.221:3338/v1/info'` | 200 (`/v1/mint/info` 404 — path does not exist); runs as root@ai-legion |

## B. micronuts side (own tooling)

| What | Command | Result |
|---|---|---|
| mint V4 token | `MINT_URL=http://127.0.0.1:3338 TESTNUT_AMOUNT=32 TESTNUT_SEND=21 cargo run -p micronuts-wallet --example print_live_token` (helper: `tools/mk_mn_token.sh <out>`) | PASS — `poll 0: state=PAID amount=32`, `minted 32 sats`, `cashuB…` 3 proofs 16+4+1, dleq=yes ×3, memo "physical loop" |
| receive any token | `MICRONUTS_WALLET_MINT=http://127.0.0.1:3338 cargo run -q -p micronuts-wallet --example receive_audit_token -- "<token>"` | decode V3/V4 (`token_compat::decode_token_any`) → swap → `SUCCESS: received 21 sats`. MemoryStore: the process exits, balance not persisted |
| ← CDK V4 / V3 | same, with `cdk-v4-21.cashu` / `cdk-v3-21.cashu` | PASS / PASS (mn-02, mn-03) |
| ← cashu-ts V4 | `cashuts-v4-21-to-mn.cashu` | PASS (mn-04) |
| ← nutshell V4 / V3 | `MICRONUTS_WALLET_MINT=http://127.0.0.1:3340 … ns-v4-21-to-mn.cashu` / `ns-v3-21-to-mn.cashu` | PASS / PASS (mn-05, mn-06) |
| V3 produce | — | **not possible**: wallet-core has no V3 encoder (only `decode_v3`); `walletport` rejects `cashuA` by design; `print_live_token` asserts `cashuB` |

## C. CDK 0.18.9 (`cdk-cli`, built with `cargo install cdk-cli --version 0.18.9 --debug --locked --root …/cdk-install --target-dir …/cdk-target`; work dir isolated via `--work-dir`, `~/.cdk-cli` untouched)

| Cell | Command | Key output |
|---|---|---|
| (1) keys/info | `$C -w $W mint-info http://127.0.0.1:3338`; `$C … mint http://127.0.0.1:3338 64` | PASS — info JSON parsed (shows `"12":{"supported":false}`); `Updated cache for http://127.0.0.1:3338 with 1 keysets`. (`get-public-keys` alone: "public not found!" until the wallet has minted there.) |
| (2) mint | `$C -w $W mint http://127.0.0.1:3338 64 --wait-duration 10` | PASS — `Quote: id=01a2b478-…, state=UNPAID` → `Quote state: PAID` → `Minted 64 sat (total: 64 sat)`. NUT-22 ws: `Error connecting: NotSupported("HTTP error: 404 Not Found")` then polling |
| (3) receive mn token | `$C -w $W receive "$(cat $TK/mn-v4-21-to-cdk.cashu)"`; `$C -w $W balance` | PASS — `Received: 21`; 64 → 85 sat. `decode-token` shows `d:{e,s,r}` per proof |
| send on | `$C -w $W send --amount 21 --mint-url http://127.0.0.1:3338 --memo "cdk to mn v4"`; `… --v3 …` | PASS — `cashuB…` (973 B, 3 proofs) and `cashuA…` (1763 B, proofs carry `dleq`) |
| (4) → micronuts | see B | PASS V4 and V3 |
| (5) NUT-07 double receive | same `receive` command again | PASS — `Http transport error Some(400): {"code":"TOKENS_ALREADY_SPENT","detail":"tokens already spent","error_kind":"TOKENS_ALREADY_SPENT"}`, exit 1, balance stays 85 |
| NUT-07 listing | `$C -w $W list-mint-proofs` | states `unspent`, "DLEQ proof included: true" |
| NUT-08 | — | fee 0 (`FeeAndAmounts { fee: 0 }`), no fee path exercised |
| NUT-09 | `$C -w $W restore http://127.0.0.1:3338` | **FAIL** — `invalid type: string "032ade…", expected struct BlindedMessage at line 1 column 80` |
| NUT-12 | (implicit) | CDK verifies DLEQ on every signature it unblinds (`Ok(_) | Err(MissingDleqProof) => ()`, else `CouldNotVerifyDleq`); mint+receive passed ⇒ proofs valid |
| melt | `$C -w $W melt --mint-url … --invoice "$(cat evidence/fake-bolt11-10sat.txt)"` | **FAIL (expected without upstream)** — `Http transport error Some(500): {"code":"PROTOCOL_ERROR",…}`; with M's dummy string CDK refuses locally: `Invalid bech32: parse failed`; balance unchanged |

## D. cashu-ts 4.7.2 (copy of `/storage/src/cashu-ts` @ 49891d4111090a70fd35744a5c6394ca35a4e8f9, `npm ci --ignore-scripts` + `npm run compile` → `lib/cashu-ts.es.js`)

Command (one process, `tokens/mn-v4-21-to-cashuts.cashu` fresh):
```
cd cashu-ts && MINT_URL=http://127.0.0.1:3338 OUT_DIR=$TK INVOICE=evidence/fake-bolt11-10sat.txt \
  node ../tools/cashu_ts_interop.mjs $TK/mn-v4-21-to-cashuts.cashu
```
```
STEP keys/info PASS keyset 0022e025867793d1 unit=sat            (NUT-02 V1 id re-derived: 00 + sha256(sorted keys)[:7])
STEP mint PASS 64 sat -> 1 proofs (sum 64)                     (quote UNPAID → PAID by poll)
STEP mint-with-requireSigDleq PASS 16 sat ok (1 proofs); requireSigDleq=true but mint advertises NUT-12: {"supported":false}
STEP receive-mn-token PASS received 21 sat in 3 fresh proofs; W1 balance now 85   (dleq=111)
STEP send-W1-to-W2 PASS W1 sent 21 (cashuB, keep 0); W2 received 21
STEP W2-send-to-mn PASS token cashuB… 21 sat in 3 proofs … -> tokens/cashuts-v4-21-to-mn.cashu
STEP nut07-double-receive PASS second receive rejected ("tokens already spent"); NUT-07 reports SPENT for all 3 original proofs
STEP nut09-restore-empty PASS fresh seed restore(0,10) -> 0 proofs (empty response handled)
STEP nut09-restore-nonempty FAIL Unsupported amount input type
STEP nut12-hasValidDleq PASS cashu-ts hasValidDleq: mn token proofs true,true,true, own proofs true (all valid)
STEP melt-quote-no-upstream FAIL protocol error: invalid demo invoice amount
STEP receive-v3-cashuA PASS received a cashuA (V3) token: 21 sat in 3 proofs
STEP v3-cashuA-decode PASS decoded a cashuA token
```
(4): micronuts receives `cashuts-v4-21-to-mn.cashu` → PASS. V3 produce: none (V4-only encoder).

## E. nutshell 0.20.0 (`cashu` CLI, `/usr/bin/python3`, isolated `CASHU_DIR=…/nutshell/home`, wallet `nightshift1`)

Native against M (`--host http://127.0.0.1:3338`): **FAIL at key loading**, so every
later cell was run through the test shim `tools/keys_shim.py` on 127.0.0.1:3340
(`systemd-run --user --unit=micronuts-nightshift-shim … -- --strip-nut20`; stopped
at the end), which (a) adds `active/input_fee_ppk/final_expiry` to `/v1/keys`,
(b) removes `pubkey` from mint-quote requests and `signature` from mint requests.
Tokens for nutshell had their `mint` URL rewritten to :3340 with `tools/retarget_token.py` (proofs untouched).

| Cell | Command | Key output |
|---|---|---|
| (1) native | `tools/ns.sh` with `MINT_URL=http://127.0.0.1:3338` | **FAIL** — `1 validation error for KeysResponse keysets.0.active Field required`; then `AttributeError: 'NoneType' object has no attribute 'supports_websocket_mint_quote'` |
| (1) via shim | `tools/ns.sh info` | PASS — `ID: 0022e025867793d1 unit: sat active: True fee (ppk): 0` |
| (2) via keys-shim only | `tools/ns.sh invoice 64` (shim without `--strip-nut20`) | **FAIL** — every 5 s `POST /v1/mint/bolt11` → 400 `QUOTE_SIGNATURE_INVALID`; CLI loops until its 5-minute limit |
| (2) via shim + strip | `tools/ns.sh invoice 64` | PASS — `Checking invoice ... Invoice paid. Balance: 64 sat` |
| (3) | `tools/ns.sh receive "$(cat $TK/mn-v4-21-to-nutshell-via-shim.cashu)"` | PASS — `Received 21 sat`. Note: `receive` wrote to `<dir>/wallet.sqlite3`, not the `-w` wallet's DB (nutshell quirk) |
| send on | `tools/ns.sh send 21 -m "nutshell to mn v4"`; `tools/ns.sh send 21 --legacy …` | PASS — `cashuB…` 535 B; `cashuA…` 1126 B (no dleq unless `--dleq`); balance 64 → 43 → 22 |
| receive V3 | `tools/ns.sh receive "$(cat $TK/cdk-v3-21-to-nutshell-via-shim.cashu)"` | PASS — `Received 21 sat` |
| (4) → micronuts | see B (via :3340) | PASS V4 and V3 |
| (5) NUT-07 double receive | same `receive` again | PASS — `Exception: Mint Error: tokens already spent (Code: TOKENS_ALREADY_SPENT)`, exit 1 |
| NUT-07 pending | `tools/ns.sh pending` → `tools/ns.sh burn -a` → `pending` | 2 pending sends listed; after `burn -a`: 0 (mint reported them spent) |
| NUT-09 | `tools/ns.sh restore` (fresh wallet `nightshift-rs`, stdin = nightshift1's mnemonic) | **FAIL** — `15 validation errors for PostRestoreResponse: outputs.0 Input should be a valid dictionary or instance of BlindedMessage [input_type=str]` |
| melt | `tools/ns.sh pay "$(cat evidence/fake-bolt11-10sat.txt)"` | **FAIL (expected)** — `Mint Error: protocol error: invalid demo invoice amount (Code: PROTOCOL_ERROR)` |

## F. Skipped wallets

- **gonuts**: not on the host; `github.com/gonuts-org/gonuts` → 404 on GitHub and on proxy.golang.org. SKIP.
- **cashu.me / eNuts / Minibits / Numo**: Android/browser only. SKIP.
- No device tests (phone PIN-locked, nucula board handled by the parent session).

## G. cashu-audit conformance (`run_matrix.py`, copy of `/storage/src/cashu-audit/conformance`)

See `evidence/cashu-audit-matrix.md` and `evidence/cashu-audit-run.log`. The harness's
built-in payer oracle (`ssh root@inr2.cashu.exchange 'sudo -u t4 … bark ln pay invoice --wait <request>'`)
was invoked with M's `lnbcdemo<N>sat1micronuts` strings, which are not bech32 bolt11, so no
payment could happen.

## H. Token inventory (`tokens/`), NUT-07 state in `evidence/tokens-nut07-states.txt`

| file | enc | who produced | state |
|---|---|---|---|
| `mn-v4-21.cashu` | V4 | micronuts `print_live_token` | **UNSPENT** (kept) |
| `mn-v3-21.cashu` | V3 | CDK `send --v3`, sats minted at M by CDK | **UNSPENT** (kept) |
| `FOR-NUCULA-v4.cashu` | V4 | micronuts `print_live_token`, `MINT_URL=http://192.168.13.221:3338` | **UNSPENT** |
| `FOR-NUCULA-v3.cashu` | V3 | CDK `send --v3` (wallet `http://192.168.13.221:3338`) | **UNSPENT** |
| `mn-v4-21-to-{cdk,cashuts,cashuts-run1-spent-in-run2,cashuts-run2-spent,nutshell,nutshell-via-shim}.cashu` | V4 | micronuts | SPENT (used in the matrix) |
| `cdk-v4-21.cashu`, `cdk-v3-21.cashu`, `cdk-v3-21-to-{cashuts,nutshell,nutshell-via-shim}.cashu` | V4/V3 | CDK | SPENT |
| `cashuts-v4-21-w1-to-w2.cashu`, `cashuts-v4-21-to-mn.cashu` | V4 | cashu-ts | SPENT |
| `ns-v4-21-to-mn.cashu`, `ns-v3-21-to-mn.cashu` | V4/V3 | nutshell (mint URL :3340) | SPENT |
