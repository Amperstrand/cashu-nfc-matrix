# A labgrid instance per host — the HP TG01 instance record

**Scope of this file: the instance record** — how the HP's own labgrid
instance is set up, regenerated and stopped, and what protects it. The
fleet-wide design (every ephemeral machine gets one; how they are
registered, coordinated and audited) is written once, elsewhere:
**amperstrand-ops `docs/PER-HOST-LABGRID.md` (amperstrand-ops#339, by
worker C of session #309)**. This file links forward to it and does not duplicate it.

Owner, 2026-12-27: *"every ephemeral machine like the hp has its own
labgrid instance which autodetects available hardware that it makes
available in a secure way."*

## 1. What this is

| | |
|---|---|
| Machine | HP Pavilion TG01 (`hp-tg01-01`), the signed ephemeral payload + Debian build root — identity, addresses and seats in the private registry: conwrt-bench `registry/devices/hp-tg01-01.yaml` |
| Hardware it owns | the Amperstrand nucula C3 (USB-Serial/JTAG console) and the ACS ACR1252U (NFC reader), both on its USB since 2026-12-27; the Samsung S20 FE joins later (a catalogue row is waiting) |
| labgrid | 26.0, one coordinator + one exporter + one relay per machine, **not** ai-legion's coordinator |
| Places | `nucula-c3` (console), `acr1252` (reader), `nfc-bench` (both — one lease for a bench cell), `phone` (placeholder until the phone is on the USB), `unclaimed-<vid>-<pid>` for anything else plugged in |
| Code | `tools/labgrid/` in this repo: `catalogue.json`, `detect.py`, `acr_relay.py`, `serial_relay.py`, `instance.sh`, `run_cells.sh`, `vm_cells.sh`, `apply_env.py` |

## 2. The decision: relay, not passthrough

The hardware stays on the host and VMs use it **through the labgrid
instance**; nothing is passed through to a VM.

| Path | How | Why not the alternative |
|---|---|---|
| nucula console | **TCP serial relay** `tools/labgrid/serial_relay.py` on the host, exported as a **`NetworkService`** (fixed port 20411). It opens the by-id port exactly as the bench host does (DTR/RTS cleared before the open, 115200 8N1 — same reset, same boot); the client reads `address`/`port` from `labgrid-client env` and opens `socket://address:port` with pyserial (`NUCULA_CONSOLE_PORT`). The port is opened on connect and closed on disconnect: an idle relay holds nothing. A catalogue row can instead say `USBSerialPort` to let labgrid serve it with ser2net (RFC2217, `rfc2217://…`) — not the default: it needs `ser2net`, opens a port chosen at acquire time (a whole range to allow through a firewall), and its modem-line acknowledgement could not be verified on a real tty from the bench this was written on | USB passthrough needs hypervisor support, root, and detaches the device from the host; the bench code would then need the device locally anyway |
| ACR1252U | **`NetworkService`** pointing at `tools/labgrid/acr_relay.py` on the host (pyscard + pcscd there). The VM runs `bench/acr_backend.py`, which has the same `SCard*` call shapes as pyscard, over one TCP session (`ACR_RELAY`) | the reader stays on the host's pcscd; the relay enforces the bench's READ-ONLY rule on the wire, for every client |
| phone | a token place only (`USBDevice`, static presence) — adb runs on the host, as on ai-legion | no change to the phone rules: never sleep a phone, never type a PIN |

The bench code stays identical on both benches: ai-legion-small keeps
opening the by-id path and its local pcscd; a VM sets two variables.

## 3. Setup — generated, never hand-written

On the HP, as the user that owns the serial device and pcscd (root on the
signed payload; a plain user in the `dialout`/`pcscd` groups elsewhere):

```bash
export HP_LG_STATE=/scratch/amperstrand/labgrid   # survives a reboot: /tmp and /var are RAM on the payload
export LG_ADDRESS=<the address VMs and ops hosts use for this machine>
export LG_BIND=<127.0.0.1 for slirp VMs | the VM-bridge or LAN address to serve the LAN>
tools/labgrid/instance.sh start
```

`start` does, in order: creates `$HP_LG_STATE/venv` (labgrid, pyscard)
once; runs `detect.py --validate`, which walks the USB (sysfs) and writes

- `env.yaml` — the exporter config,
- `places.json` — the places with their match patterns,
- `report.json` — found / missing / unclaimed,

starts the processes (tmux session `lg-<name>`, windows `coordinator`,
`exporter`, `relay` — the read-only ACR relay — and one `serial-<group>`
per console on the USB; logs in `$HP_LG_STATE/log/`), and creates the
places and their matches on the coordinator (idempotent).

Nothing else is written by hand. The catalogue (`tools/labgrid/catalogue.json`)
is the only edited file: a device gets a row (VID:PID, optional iSerial,
role, resource, places) and the next `start` emits it.

**Drift tripwire:** `tools/labgrid/instance.sh check` regenerates and
compares the exporter config with the one on disk (exit 1 = the USB is not
what the config was generated from).

## 4. Security — labgrid has no authentication

What protects this instance, in order of importance:

1. **Bind.** The coordinator (`labgrid-coordinator -l $LG_BIND:20408`) and
   the relay (`--listen $LG_BIND:20410`) bind one address. With slirp VMs
   (`LG_BIND=127.0.0.1`) nothing leaves the machine: a VM reaches the host
   as `10.0.2.2`, which is local. To serve the LAN or a VM bridge, bind that
   address and apply the firewall below. Never `0.0.0.0` when one address
   will do.
2. **Firewall allowlist** (`tools/labgrid/instance.sh firewall` prints the
   rules; `--apply` runs them as root and echoes each one):

   | source | → target |
   |---|---|
   | the CI VM subnet (when VMs sit on a bridge) | coordinator 20408, ACR relay 20410, the console relay 20411 (+1 per console) — and, only for a `USBSerialPort` row, the ser2net ports labgrid picks at acquire time (32768–60999) |
   | the ops hosts (ai-legion, ai-legion-small) | coordinator 20408, ACR relay 20410, the console relay 20411 |

   The default incoming policy must be deny for an allowlist to mean
   anything; the script reports it and never changes it. With a loopback
   bind there is nothing to firewall and the script says so.
3. **The exporter talks only to its own coordinator** — it is started with
   `-c $LG_BIND:20408` and publishes `--hostname $LG_ADDRESS`.
4. **The ACR relay is read-only by construction**: CLA `00` with SELECT,
   READ BINARY or GET RESPONSE only; UPDATE/WRITE/ERASE BINARY, VERIFY and
   every proprietary CLA (the `FF`/`D4` reader-memory commands of the
   CE-write wedge class) are refused before the reader. One session at a
   time; a dropped connection releases the card; a failed PC/SC call
   carries no data. `--allow INS` widens the list on purpose and is logged.
   The console relay is read-write by nature (a console) and holds the port
   only while one client is connected; a second client gets `busy`.
5. **Signed leases**: every acquire is made as
   `LG_USERNAME='<repo>#<issue>~est=<t>~<slug>'` (house convention), so
   `labgrid-client who` names the lane. **No slash in it** — labgrid 26.0
   records the acquirer as `<host>/<user>` and splits on `/`; a slash
   breaks every later client command on that coordinator (found
   2026-12-27, `tools/labgrid/tests/test_acr_relay.py`).
6. **Exclusivity stays labgrid's**: `nucula-c3`, `acr1252` and `nfc-bench`
   match the same resources, so only one of them can be held at a time.

## 5. Running the cells

```bash
tools/labgrid/run_cells.sh                      # nfc-bench: cells 1–3
tools/labgrid/run_cells.sh --with-micronuts     # + cell 4
```

One throwaway Debian 13 cloud VM (QEMU/KVM, user-mode networking, disk
deleted at exit) is provisioned once (venv with labgrid + pyserial + pytest,
this repository at `--ref`, default `ci/hp-labgrid`) and runs
`tools/labgrid/vm_cells.sh`: flock → acquire the composite place under the
signed lease → `labgrid-client env` → `apply_env.py` → the cells → release
on every exit path.

| cell | command in the VM | gate |
|---|---|---|
| 1 | `python3 -m pytest suites/test_nucula_console_parse.py -q` | plain, no hardware |
| 2 | `pytest suites/test_t6_nucula_wallet_console.py --hil` | under tmux, as always |
| 3 | `python3 bench/nucula_acr_read.py` | present first; the ACR READ-ONLY |
| 4 (`--with-micronuts`) | `cargo +stable test -p cashu-core-lite -p micronuts-mint` against an in-VM `micronuts-audit-adapter` (`MICRONUTS_ADAPTER_BIND=0.0.0.0`, port 3338, in-memory) | never `--workspace` (micronuts AGENTS.md) |

Evidence per run under `evidence/2026-12-27-hp-labgrid/runs/<id>/`:
`vm-launch.txt` (the exact qemu line), `times.txt` (boot, provision, job
wall times), `cells.log`, and the VM's own output (`acquire.txt`,
`env-acquired.yaml`, `who.txt`, per-cell logs, `verdicts.txt`).

The GitHub workflow (`.github/workflows/hp-labgrid.yml`) is
**workflow_dispatch only** (owner rule 2026-12-04) and runs the same two
scripts. No self-hosted runner is registered for it; until the owner
registers one on the HP (an ordinary user, never root, in the `kvm`
group), a dispatch queues and starts nothing — the manual entry point
above is the real one.

## 6. Stop

```bash
tools/labgrid/instance.sh stop
```

kills exactly this instance's tmux session (or the pid files it wrote).
The generated config and the places stay in `$HP_LG_STATE`; `start`
brings the instance back as it was, re-generated from the USB.

## 7. Status of this record (2026-12-27, session #309 worker A)

Verified on ai-legion-small with the real tools, on loopback, with scratch
names and the bench flock — `evidence/2026-12-27-hp-labgrid/`:

- the generator on real sysfs, its output accepted by labgrid 26.0's own
  exporter parser and by a running exporter (26 unit tests + a live run);
- coordinator, exporter, relay and places started by `instance.sh`; acquire
  under a slash-free signed lease, `env`, a second user refused, release;
- the relay against a real pcscd: readers listed, a card connected, the
  write and proprietary APDUs refused;
- the console over the TCP serial relay, end to end against a fake board
  on a PTY pair: `NuculaConsole` opens `socket://…`, sees the prompt after
  1.1 s, `status` parses, `selftest` answers "self-tests PASSED"; an absent
  board fails in 3 s with the reason in the boot tail
  (`evidence/2026-12-27-hp-labgrid/serial-relay-pty-run.txt`);
- `instance.sh start`, `status`, `check` (drift tripwire: "same as …") and
  `stop` on the relay default; the firewall print with the console port;
- the VM path: `run_cells.sh` boots the Debian cloud VM, it reaches the
  host's coordinator as a labgrid client, acquires, runs cell 1, releases
  (timings in `evidence/2026-12-27-hp-labgrid/local-vm-run/`).

**Not verified — on the HP itself, because this session had no login there**
(ssh is public-key only with the owner's keys baked into the payload; every
ops-host key was refused, see `evidence/2026-12-27-hp-labgrid/hp-access.txt`):

- that the two boards are on the HP's USB (`detect.py` run there),
- the console relay on the real nucula tty (proven only against a fake
  board on a PTY; the open/reset behaviour it relies on is the one the bench
  host has used since 2026-12-26), and ser2net's RFC2217 serving on a real
  tty (the alternative; on a PTY stand-in it answered the Telnet negotiation
  but not the modem-line request a PTY cannot satisfy — `rfc2217-pty-probe.txt`),
- cells 2–4 on the physical boards, the firewall `--apply` (root), the
  workflow (no runner).

The first run on the HP is therefore: `instance.sh start` → read
`report.json` (both boards `found`) → `run_cells.sh` → keep the evidence.

## 8. What labgrid 26.0 taught (for the fleet design)

- `USBSerialPort` is selected by a udev **`match` mapping**; a `port:` alone
  is overwritten and matches *any* USB tty.
- A static token (`USBDevice`, no export backend) sends its params to the
  coordinator as protobuf map values — **scalars only**: its match is a
  *string*. An exported class builds its resource locally: its match is a
  *mapping*. The generator emits both forms; `--validate` checks both paths.
- Only `USBSerialPort`/`RawSerialPort` are served remotely (ser2net, started
  on acquire — which **opens the port and resets the nucula**); a
  `NetworkService` is the one stock resource that carries a host + fixed
  port to a client — which is why both relays are exported that way.
- `LG_STATE` and `LG_INITIAL_STATE` are labgrid-client's own variables
  (strategy state); this tooling uses `HP_LG_STATE`.
- `labgrid-exporter` takes `-c HOST:PORT`, `labgrid-client` takes `-x`.
- pyserial's `rfc2217://` handler takes no `write_timeout`.
