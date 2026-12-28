# ACR1252 ↔ nucula C3 — known good, and a payment over NFC (2026-12-27, session #309, owner at the bench)

Board: nucula C3 on the ACR1252U antenna, stock `Amperstrand/nucula` `main` `f6ebeabe` (no firmware change
needed). Tools: `bench/nucula_acr_read.py`, `bench/nucula_acr_pay.py` (the ACR is read-only towards itself;
writes go to the remote tag only).

| step | result | evidence |
|---|---|---|
| board presents `nfc url https://example.com/?p=acr-kg-1`; ACR reads it | **PASS**, every APDU 0.01 s: SELECT NDEF app 9000, CC `000f20003b00340406e10470ff0000` (byte-identical to cashu.me's), NLEN 0x001c, NDEF = URI record `https://example.com/?p=acr-kg-1` | `acr-reads-url-console.log` (board: SELECT AID, CC, NDEF) |
| board `nfc request 21` → NDEF text record `creqAo2FhFWF1Y3NhdGFz9Q` (NUT-18, a=21, sat) read by the ACR | **PASS** | `pay-v3-cashuA-console.log` ("creq: …", "NDEF message set: 32 bytes") |
| host pays: V3 `cashuA` token (21 sat, 3 proofs, minted by CDK at the micronuts mint) written as an NDEF text record, NLEN last, 57 × ≤32 B UPDATE BINARY | **PASS** in 0.7 s | same |
| board redeems: POST /v1/mint/swap 200, "swap: 3 inputs -> 3 new + 0 change (fee=0)", "received 21 sat (3 proofs)", saved to flash, "redeemed 21 sat" | **PASS**, balance 0 → 21 sat; request → redeemed 4.7 s | same |

## What it cost to learn (all three are reproducible)

1. **V4 `cashuB` is refused over NFC** on stock main: "nfc: cashu token (981 chars)" → `E nfc: token decode failed`; the V3 `cashuA` token of the same value is accepted. A payer that sends V4 (cashu.me's default) cannot pay this board as it is.
2. **NLEN must be written last.** With the length in the first chunk the board logged "NLEN header: 991 / complete NDEF message received (993 bytes)" after a single 32-byte chunk, parsed a half-written buffer, failed, and dropped the tag; the reader's next APDU then hung ~200 s in pcscd.
3. **An idle board is a mute Type-4 tag.** Not presenting, it still activates for a reader (ATR `3b 83 80 01 80 77 80 75` on the ACR) but answers nothing: APDUs hang, and the phone logged `Tag detected` → `NDEF detection timed out (0xB2)` once at 08:51Z and nothing after. Present first, then read. (Filed as Amperstrand/nucula#57.)

## Not done

- The same cells with the phone as the reader (board on the phone's coil): two 70 s presentations on 2026-12-27 10:23Z with the phone unlocked and polling gave nothing on either side (`phone-ts{A,B}-console.log`); the board was then not on the phone's coil.
