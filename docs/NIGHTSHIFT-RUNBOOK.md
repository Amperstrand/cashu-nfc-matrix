# Phone ↔ nucula, overnight: what the 2026-12-26 nightshift established and how to run it

Session #309 (`ops-checkin`, 8 h unattended). Evidence: `evidence/2026-12-26-nightshift/`.
Read with `AGENTS.md`, `docs/geometry.md` and `bench/PROTOCOL.md`.

## 1. Facts measured that night (no hands at the bench)

> **Read with the date.** Since 2026-12-27 11:33Z the **ACR1252 and the nucula C3 are
> on the HP's USB** (host `hp-tg01-01`), on the HP's own labgrid once `ci/hp-labgrid`
> lands (Amperstrand/conwrt-bench#229; `AGENTS.md`, "Two benches since 2026-12-27").
> The rows below say "on ai-legion-small" because that is where the board and the reader
> were that night.

| what | fact | evidence |
|---|---|---|
| nucula C3 console | USB-Serial/JTAG **on ai-legion-small**: `/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_90:DA:72:9A:50:18-if00`; opening it resets the chip once; prompt after ~15 s (the firmware's WiFi wait); usable offline | `evidence/.../nucula-boot-console.log` |
| firmware on the board at 22:10Z | a nucula-wallet variant built by the boltcard device bench on 2026-12-13 (IDF v5.5.5, table nvs@0x9000/0x26000 · phy@0x2f000 · factory@0x30000/0x1d0000 · coredump@0x3f0000); adds `nfc url <https-url>`, `nfc ndef <hex>`, `wstat`; stored WiFi credentials match **no** AP in range (`reason: 201`), wallet empty (`wstat`: blob=0, proofs_loaded=0, mints 0/3) | same |
| board self-tests | PASSED (sha256, hash_to_curve, blind/unblind, DLEQ, NUT-13 k=0..4, keyset id v1+v2, unit formats, cashu_json quote shapes, cashu_cbor V4 round-trip, wallet fees/units/select_proofs) | `evidence/.../nucula-selftest.log` |
| crypto cost on the C3 | hash_to_curve 3489 µs/op · blind_message 19879 µs/op · verify_dleq 56764 µs/op | `evidence/.../nucula-bench.log` |
| **geometry** | the board sits in **nobody's** RF field: three 45–120 s presentations, 0 reader activations on the board, no tag dispatch in the phone's logcat, the ACR1252 PICC ATR never moved off `3b 81 80 01 80 80` (its own emulated tag, holding the boltcard bench's `https://example.com/?p=…&c=…` URL) | `evidence/.../geometry-probe-01.json` |
| ACR1252 | in pcscd as `ACS ACR1252 Dual Reader [ACR1252 Dual Reader PICC] 01 00`, healthy; its emulated Type-4 tag is live (READ-only here: the CE-write wedge rule stands) | `evidence/.../geometry-probe-01.json` |
| phone | Samsung S20 FE (SM-G780F, Android 13), adb `RF8NB01ZYAH`, WiFi 192.168.13.152, NFC on; cashu.me 1.0, minibits 0.4.5, Numo 1.9 installed but in the **disabled** list (`pm list packages -d`); **PIN keyguard set 2026-11-11** | `evidence/.../phone-facts.txt` |
| nucula CCID reader stack | `nucula-ccid-broker.service` + `pcscd-lane@nucula` exist only on ai-legion, both dead since the USB moved to ai-legion-small (2026-10-31): no `Nucula CCID` reader anywhere tonight | read-only survey, session notes |
| mint | no micronuts mint on the bench: `micronuts-demo-mint` disabled on ai-legion, binary gone; `:3338` there is a loopback-only CDK `pecan-mintd` | same |

## 2. The two incidents worth a rule

1. **Never put a bench phone to sleep before reading `dumpsys lock_settings`.**
   To re-arm Samsung's tag discovery (`NfcService: Nfc does not discovery NFC tag and p2p any more. To recovery it, Screen should be turned off and then on again`, logged since 12-15) this session sent `KEYCODE_SLEEP` + `KEYCODE_WAKEUP`. The phone has a PIN. It has been `ON_LOCKED` since 22:13Z, and nothing can reach its foreground until a human types the PIN — the bench rule is *no PIN typed by tooling* (boltcard campaign hard rules; `test_phone_locked_raises_and_never_sends_pin`). Every phone-side cell of this night was lost to that one command. `bench/nucula_geometry_probe.py` now reports `lock_credential` and `sleep_is_safe` and never sleeps the phone.
3. **Present first, then read; one poller per field.** An idle board is a mute Type-4 tag (readers hang, the phone logs `NDEF detection timed out` and never retries), and a reader in the same field as the phone silences both. Wait for `nfc: PN7160 ready` (after `mint add <https url>` it comes seconds after the prompt) before presenting. Write a tag NLEN last. Over NFC the stock firmware takes V3 `cashuA` tokens only — cashu.me's V4 default is refused (Amperstrand/nucula#57).
2. **The wallets on the bench phone are disabled.** `pm list packages -d` lists `com.cashu.me`, `com.minibits_wallet`, `com.electricdreams.numo` (`enabled=4`, disabled-until-used). `pm enable` is **refused** in that state ("Shell cannot change component state"); what enables one is **launching it** (`ui.launch_app()`, verified 2026-12-27). Before any wallet test: launch the ones you need, and note which ones you enabled so the state can be restored (`pm disable-user --user 0` leaves `enabled=3`). The suite fixture `phone_place` used to *unconditionally enable* the two boltcard HCE apps on teardown although they are kept disabled on this bench — fixed 2026-12-27: it restores the state it finds.

## 3. Preflight for the next window (hands needed for step 3)

**Two benches since 2026-12-27** (`AGENTS.md`, "Two benches"): the phone is on
ai-legion-small's seat of the ai-legion coordinator; the nucula C3 and the ACR1252 are
on the HP, on the HP's labgrid. Every command below takes its coordinator from
`LG_COORDINATOR` — the bench it runs on — as `ci/hp-labgrid` lands it. Until that merge
there is only the ai-legion coordinator, and its places `nucula-c3`, `ccid-nucula` and
`ref-acr1252-small` are phantoms with a HARDWARE MOVED comment: **never acquire them.**

```bash
ops-checkin check && ops-checkin start "phone x nucula NFC/Cashu" --place phone-s20 --place nucula-c3 --est 5h
flock /tmp/amperstrand-bench.lock true                                   # flock BEFORE labgrid, never after
export LG_USERNAME='<repo>#<issue>~est=5h~<slug>'                        # the hold is signed with the SESSION issue
LG_COORDINATOR=192.168.13.208:20408 labgrid-client -p phone-s20 acquire # the ai-legion coordinator: the phone
labgrid-client -p nucula-c3 acquire                                     # run on the HP: LG_COORDINATOR there is its coordinator
```

3. **Unlock the phone by hand** (the owner types the PIN) and **lay the nucula board on the phone's coil** — phone face-up on a non-metal surface, board's PN7160 antenna area centred on the upper back of the phone (`docs/geometry.md`). Then let the probe say whether it couples — it is the arbiter, not the eye:

```bash
python3 bench/nucula_geometry_probe.py --secs 45 --acr --json evidence/<date>/geometry.json
# verdict.one_line: "a reader activated the nucula tag; coupled to: phone"  <- only now are the NFC cells runnable
```

4. State, read-only: `python3 bench/nucula_console.py status` (board: wifi, nfc, mints) and
   `adb -s RF8NB01ZYAH shell 'dumpsys nfc | grep -E "State|Screen"; pm list packages -d -3'`.

## 4. The cells

| cell | board runs | phone runs | command | status 2026-12-27 |
|---|---|---|---|---|
| board self-tests, crypto cost, wallet state | nucula wallet fw | — | `python3 -m pytest suites/test_t6_nucula_wallet_console.py --hil -v` | **green** (5/5, 2026-12-26) |
| board ↔ bench mint over the console (no NFC) | nucula wallet fw, on WiFi | — | `NUCULA_MINT_URL=http://192.168.13.221:3338 python3 -m pytest suites/test_t7_nucula_wallet_cashu.py --hil -v` | green over the console 2026-12-26; 2026-12-27: the board also speaks **TLS to `https://testnut.cashu.space`** (`mint add` → 3 keysets) |
| phone **reads** the board's request and pays (nucula card emulation) | nucula wallet fw: `nfc request <sat>` (only after the console line `nfc: PN7160 ready`, ~5.5 s after the prompt; earlier it answers `error: NFC not available`) | cashu.me 1.0 **Send → Tap** = "Contactless" screen, `dumpsys nfc` `mEnableReader: true`; wallet funded with 136 sat on testnut by typed tokens | `python3 bench/nucula_request_cell.py --amount N --out evidence/<d>/req-N` | **both entry points verified 2026-12-27; the exchange itself not reached** — the board sat in nobody's field all morning (evidence/2026-12-27-phone-nfc) |
| URL over NDEF, phone as reader | `nfc url <https-url>` | system tag dispatch (no wallet) | `python3 bench/nucula_request_cell.py --url … --out evidence/<d>/url-N` | not reached (geometry) |
| phone **presents**, board reads and writes the token (nucula reader) | ccid-firmware-rs `c3-ccid` + broker + `pcscd-lane@nucula` | cashu.me *Receive* (armed request) | `suites/test_t5_payment_roundtrip.py -m payer` `[Nucula CCID]` | blocked: the reader stack is stranded on ai-legion |
| ACR reads the phone (reference) | — | cashu.me armed request | `HIL_PLACE_ACR=ref-acr1252-small pytest suites/test_t2_tap_read.py -k "cashu_me or unarmed" --hil` | ACR healthy; phone unlocked but **off the ACR antenna** (its own emulated tag answers: ATR `3b 81 80 01 80 80`). NB `-k ACR1252` selects the *numo* test, not the cashu.me ids |
| T5 payment round trip [ACR1252] | — | cashu.me | `suites/test_t5_payment_roundtrip.py -m payer` | **not runnable here**: `bench/mint_token.sh` needs the rig (`/opt/bench/nucula-rig/rig`, absent) and `bench_places` would acquire `m5stick` |
| **ACR reads the board, a host wallet pays the board** (the phone cell with the ACR1252 as the stand-in reader) | nucula wallet fw: `nfc url …`, `nfc request <sat>` | — (host wallet: a V3 cashuA token at the board's mint) | `python3 bench/nucula_acr_read.py`; `python3 bench/nucula_acr_pay.py --amt 21 --token-file <v3 token>` | **GREEN 2026-12-27**: URL read; 21 sat request → token written (NLEN last, 57 × 32 B, 0.7 s) → board redeems, balance 0 → 21, 4.7 s (`evidence/2026-12-27-phone-nfc/acr-nucula/`) |

## 5. Teardown

`nfc stop` on the board; release the three places under the same signed name; restore the wallet enable-states you changed; `ops-checkin stop "<summary>" --status idle`. Firmware left on the board and the mint unit left running are written in `RESULTS.md` each time.

## 6. Follow-ups filed by this session

See `RESULTS.md` §Follow-ups.

## 7. Running the suites on ai-legion-small as `ubuntu` (2026-12-27)

1. **Unprivileged by construction.** `ubuntu` is in the `sudo` group here; the
   fixtures' `sudo -n` calls (USB bind/unbind, `systemctl`) would really run.
   Put a refusing `sudo` shim first in PATH
   (`PATH=/tmp/opencode/nosudo:$PATH`, a script that prints why and exits 126).
   With it the field arbiter's grants are no-ops and the ACR stays bound.
2. **Name the ACR seat**: `HIL_PLACE_ACR=ref-acr1252-small` (default is the
   ai-legion name `ref-acr1252`, which does not exist on this coordinator).
3. **The board needs ~5.5 s after the prompt** before any `nfc request`
   (`nfc: PN7160 ready` in the console); `nfc url` does not care.
   `bench/nucula_request_cell.py` waits for it.
4. **Launching a wallet enables it.** A package in `pm list packages -d` with
   `enabled=4` (disabled-until-used) is enabled by `ui.launch_app()`;
   `pm enable` is refused for it while it is in that state. `pm disable-user
   --user 0 <pkg>` afterwards leaves it at `enabled=3`, not 4.
5. **T0b's `COUPLES` is not phone-on-ACR.** The ACR1252's PICC slot always
   presents its own emulated tag (ATR `3b 81 80 01 80 80`, CC
   `001720010000ff0406e10401000000`); the phone's HCE ATR through the ACR is
   `3b 88 80 01 00 00 00 00 80 81 71 00 79`. Only T2's read tells them apart.
6. **One console session**: everything that opens the board's port runs under
   `flock /tmp/nucula-console.lock` (the probe loop and the cell runner), and
   the runner takes that lock itself — never wrap it in `flock` again.
7. **minibits follows the sensor**: with auto-rotate on and the phone lying
   landscape it renders 2400×1080; the 3-button nav bar sits at the right edge
   and is not app UI. It is not FLAG_SECURE: screenshots are the fast way in.
