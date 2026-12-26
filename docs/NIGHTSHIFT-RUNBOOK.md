# Phone ↔ nucula, overnight: what the 2026-12-26 nightshift established and how to run it

Session #309 (`ops-checkin`, 8 h unattended). Evidence: `evidence/2026-12-26-nightshift/`.
Read with `AGENTS.md`, `docs/geometry.md` and `bench/PROTOCOL.md`.

## 1. Facts measured that night (no hands at the bench)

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
2. **The wallets on the bench phone are disabled.** `pm list packages -d` lists `com.cashu.me`, `com.minibits_wallet`, `com.electricdreams.numo` (`enabled=4`). Before any wallet test: `pm enable` the ones you need, and note which ones you enabled so the state can be restored. The suite fixture `phone_place` still *unconditionally enables* the two boltcard HCE apps on teardown (`suites/conftest.py:168-173`) although they are kept disabled on this bench — fix that before the next unattended run.

## 3. Preflight for the next window (hands needed for step 3)

```bash
ops-checkin check && ops-checkin start "phone x nucula NFC/Cashu" --place phone-s20 --place nucula-c3 --place ref-acr1252-small --est 5h
flock /tmp/amperstrand-bench.lock true                                   # flock BEFORE labgrid, never after
export LG_USERNAME='<repo>#<issue>~est=5h~<slug>'                        # the hold is signed with the SESSION issue
labgrid-client -x 192.168.13.208:20408 -p phone-s20 acquire
labgrid-client -x 192.168.13.208:20408 -p nucula-c3 acquire            # ccid-nucula cannot be held at the same time: one resource
labgrid-client -x 192.168.13.208:20408 -p ref-acr1252-small acquire
```

3. **Unlock the phone by hand** (the owner types the PIN) and **lay the nucula board on the phone's coil** — phone face-up on a non-metal surface, board's PN7160 antenna area centred on the upper back of the phone (`docs/geometry.md`). Then let the probe say whether it couples — it is the arbiter, not the eye:

```bash
python3 bench/nucula_geometry_probe.py --secs 45 --acr --json evidence/<date>/geometry.json
# verdict.one_line: "a reader activated the nucula tag; coupled to: phone"  <- only now are the NFC cells runnable
```

4. State, read-only: `python3 bench/nucula_console.py status` (board: wifi, nfc, mints) and
   `adb -s RF8NB01ZYAH shell 'dumpsys nfc | grep -E "State|Screen"; pm list packages -d -3'`.

## 4. The cells

| cell | board runs | phone runs | command | status 2026-12-26 |
|---|---|---|---|---|
| board self-tests, crypto cost, wallet state | nucula wallet fw | — | `python3 -m pytest suites/test_t6_nucula_wallet_console.py --hil -v` | **green** (5/5) |
| board ↔ bench mint over the console (no NFC) | nucula wallet fw, on WiFi | — | `NUCULA_MINT_URL=http://192.168.13.221:3338 python3 -m pytest suites/test_t7_nucula_wallet_cashu.py --hil -v` | see `RESULTS.md` |
| phone **reads** the board's request and pays (nucula card emulation) | nucula wallet fw: `nfc request <sat>` | cashu.me *Send → Tap*, or minibits reader mode | `NfculaConsole.nfc_request(amt)` + the wallet driver | **not reached**: geometry + lock |
| phone **presents**, board reads and writes the token (nucula reader) | ccid-firmware-rs `c3-ccid` + broker + `pcscd-lane@nucula` | cashu.me *Receive* (armed request) | `suites/test_t5_payment_roundtrip.py -m payer` `[Nucula CCID]` | blocked: the reader stack is stranded on ai-legion |
| ACR reads the phone (reference) | — | cashu.me armed request | `suites/test_t2_tap_read.py` | ACR healthy; phone locked |

## 5. Teardown

`nfc stop` on the board; release the three places under the same signed name; restore the wallet enable-states you changed; `ops-checkin stop "<summary>" --status idle`. Firmware left on the board and the mint unit left running are written in `RESULTS.md` each time.

## 6. Follow-ups filed by this session

See `RESULTS.md` §Follow-ups.
