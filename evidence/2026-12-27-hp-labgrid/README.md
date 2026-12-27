# Evidence — the HP labgrid spike (2026-12-27, session #309, worker A)

What was run, where, and what it does and does not show. The HP itself was
never logged into from this lane (see `hp-access.txt`); everything below was
taken on ai-legion-small with the real tools, on loopback, with scratch
names and the bench flock held.

| file | what it shows |
|---|---|
| `hp-identity.txt` | the HP: hostname, address, ssh target, OS, VM mechanisms on the box |
| `hp-access.txt` | how it was found; ssh public-key refusals; `lsusb` on both ops hosts (the boards are on neither) |
| `detect-ai-legion-small.txt` | `tools/labgrid/detect.py --validate` on a real host: the generated exporter config, placeholders and unclaimed devices |
| `labgrid-loopback-run.txt` | `instance.sh start/status`; acquire under a signed lease, `env`, a second user refused, release; the slash-in-lease finding |
| `relay-real-pcscd.txt` | `acr_relay.py` against a real pcscd: readers, connect, write and proprietary APDUs refused |
| `serial-relay-pty-run.txt` | the DEFAULT console path: `NuculaConsole` over `socket://` through `serial_relay.py` against a fake board (prompt 1.1 s, `status`, `selftest`); an absent board fails in 3 s with the reason |
| `rfc2217-pty-probe.txt` | the alternative (labgrid's ser2net/RFC2217 serving): how far it was proven without the board, and what to verify first on the HP |
| `firewall-print-loopback-bind.txt`, `firewall-print-hp-lan-bind.txt` | the allowlist `instance.sh firewall` prints for the two bind modes (nothing was applied) |
| `unit-tests.txt` | `python3 -m pytest tools/labgrid/tests suites/test_nucula_console_parse.py -q` |
| `local-vm-run/` | `run_cells.sh --place phone` on ai-legion-small: the qemu line (`vm-launch.txt`), boot and provision times, the VM's acquire/env/who/release and cell outputs |

`local-vm-run/times.txt`: boot 13 s (KVM), provision 73 s. From inside the
VM (Debian 13, labgrid 26.1): `acquired place phone` as
`cashu-nfc-matrix#309~est=2h~hp-labgrid` via `10.0.2.2:20490`, cell 1
`8 passed`, `released place phone`. Cells 2 and 3 fail there by design:
this host has no nucula and no ACR.

Not in this directory, because it did not happen yet: anything on the HP —
the real `detect.py` report, the three board cells, the micronuts cell, the
firewall `--apply`, the workflow run.
