#!/usr/bin/env bash
# instance.sh — one machine's own labgrid instance: coordinator + exporter + ACR relay + places.
#
# Every machine that owns bench hardware runs this (owner 2026-12-27: "every
# ephemeral machine like the hp has its own labgrid instance which autodetects
# available hardware that it makes available in a secure way").  Nothing here is
# written by hand except the catalogue: the exporter config and the places are
# GENERATED from the machine's USB (tools/labgrid/detect.py) on every start.
#
#   instance.sh start        generate the config, start the three processes, apply the places
#   instance.sh status       what runs, what the coordinator has, who holds what
#   instance.sh stop         stop exactly the processes this script started
#   instance.sh firewall     print the allowlist rules for this instance (no change)
#   instance.sh firewall --apply   apply them (root; every command is echoed and logged)
#   instance.sh check        drift tripwire: is the USB still what the config was generated from?
#
# Environment (all optional except LG_ADDRESS for start):
#   LG_ADDRESS     the address clients reach this machine on (the VM bridge, or the LAN address)
#   HP_LG_STATE       where state lives — must SURVIVE a reboot (not /tmp, not RAM): default /scratch/amperstrand/labgrid
#   LG_NAME        exporter name: default $(hostname)
#   LG_BIND        address the processes bind to: default 127.0.0.1 (slirp VMs reach it as 10.0.2.2;
#                  a VM bridge or LAN clients need the bridge/LAN address instead)
#   LG_COORD_PORT  default 20408;  ACR_RELAY_PORT default 20410 (one per reader);
#                  SERIAL_RELAY_PORT default 20411 (one per console: tools/labgrid/serial_relay.py)
#   LG_VENV        the venv with labgrid + pyscard: default $HP_LG_STATE/venv (created on first start)
#   LG_OPS_HOSTS   space-separated ops hosts allowed to the coordinator and relay
#                  (default: the two ai-legion hosts; override for another site)
#   LG_VM_SUBNET   the CI VM subnet when VMs sit on a bridge (empty = slirp: VM traffic is local)
#
# Processes run under tmux session "lg-<LG_NAME>" (one window each); without tmux
# they are started with setsid/nohup and pid files under $HP_LG_STATE/run/.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
LG_ADDRESS=${LG_ADDRESS:-}
HP_LG_STATE=${HP_LG_STATE:-/scratch/amperstrand/labgrid}
LG_NAME=${LG_NAME:-$(hostname)}
LG_BIND=${LG_BIND:-127.0.0.1}
LG_COORD_PORT=${LG_COORD_PORT:-20408}
ACR_RELAY_PORT=${ACR_RELAY_PORT:-20410}
SERIAL_RELAY_PORT=${SERIAL_RELAY_PORT:-20411}
LG_VENV=${LG_VENV:-$HP_LG_STATE/venv}
LG_OPS_HOSTS=${LG_OPS_HOSTS:-"192.168.13.208 192.168.13.221"}
LG_VM_SUBNET=${LG_VM_SUBNET:-}
SESSION="lg-$LG_NAME"
LOGDIR=$HP_LG_STATE/log
lg() { "$LG_VENV/bin/labgrid-client" -x "$LG_BIND:$LG_COORD_PORT" "$@"; }

# LG_STATE and LG_INITIAL_STATE are labgrid-client's own (a strategy state to switch
# into); if the operator's shell carries them, every client call here would derail.
unset LG_STATE LG_INITIAL_STATE

say() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }

need_venv() {
    if [ ! -x "$LG_VENV/bin/labgrid-coordinator" ]; then
        say "creating $LG_VENV (labgrid, pyscard)"
        mkdir -p "$HP_LG_STATE"
        python3 -m venv "$LG_VENV"
        "$LG_VENV/bin/pip" install --quiet labgrid pyscard
    fi
    export PATH=$LG_VENV/bin:$PATH
    command -v ser2net >/dev/null 2>&1 \
        || say "note: ser2net is not installed — a catalogue row with resource USBSerialPort could not be served (the default serial relay needs nothing but pyserial)"
}

start_bg() {  # name, command...
    local name=$1; shift
    mkdir -p "$LOGDIR" "$HP_LG_STATE/run"
    if command -v tmux >/dev/null 2>&1; then
        if tmux has-session -t "$SESSION" 2>/dev/null && tmux list-windows -t "$SESSION" -F '#W' | grep -qx "$name"; then
            say "$name already running (tmux $SESSION:$name)"; return
        fi
        if ! tmux has-session -t "$SESSION" 2>/dev/null; then
            tmux new-session -d -s "$SESSION" -n "$name" "$* > $LOGDIR/$name.log 2>&1"
        else
            tmux new-window -t "$SESSION" -n "$name" "$* > $LOGDIR/$name.log 2>&1"
        fi
        say "started $name (tmux $SESSION:$name, log $LOGDIR/$name.log)"
    else
        if [ -f "$HP_LG_STATE/run/$name.pid" ] && kill -0 "$(cat "$HP_LG_STATE/run/$name.pid")" 2>/dev/null; then
            say "$name already running (pid $(cat "$HP_LG_STATE/run/$name.pid"))"; return
        fi
        setsid nohup "$@" > "$LOGDIR/$name.log" 2>&1 < /dev/null &
        echo $! > "$HP_LG_STATE/run/$name.pid"
        say "started $name (pid $!, log $LOGDIR/$name.log)"
    fi
}

pids_of() {  # name
    if command -v tmux >/dev/null 2>&1 && tmux has-session -t "$SESSION" 2>/dev/null; then
        tmux list-panes -s -t "$SESSION" -F '#W #{pane_pid}' 2>/dev/null | awk -v n="$1" '$1==n{print $2}'
    elif [ -f "$HP_LG_STATE/run/$1.pid" ]; then
        cat "$HP_LG_STATE/run/$1.pid"
    fi
}

cmd_start() {
    [ -n "$LG_ADDRESS" ] || { say "LG_ADDRESS is required: the address clients use to reach this machine"; exit 2; }
    need_venv
    mkdir -p "$HP_LG_STATE"
    say "generating the exporter config and places from this machine's USB"
    "$LG_VENV/bin/python3" "$HERE/detect.py" --validate --address "$LG_ADDRESS" --name "$LG_NAME" \
        --relay-port "$ACR_RELAY_PORT" --serial-relay-port "$SERIAL_RELAY_PORT" -o "$HP_LG_STATE"
    start_bg coordinator labgrid-coordinator -l "$LG_BIND:$LG_COORD_PORT"
    start_bg exporter labgrid-exporter -c "$LG_BIND:$LG_COORD_PORT" -n "$LG_NAME" \
        --hostname "$LG_ADDRESS" "$HP_LG_STATE/env.yaml"
    start_bg relay "$LG_VENV/bin/python3" "$HERE/acr_relay.py" --listen "$LG_BIND:$ACR_RELAY_PORT" \
        --log "$LOGDIR/relay-calls.log"
    # one TCP serial relay per console row: the port to open and the port to listen on
    # come from the generated places.json (report.json's "consoles")
    "$LG_VENV/bin/python3" - "$HP_LG_STATE/places.json" <<'PYEOF2' > "$HP_LG_STATE/run/serial-relays.txt"
import json, sys
for c in json.load(open(sys.argv[1])).get("consoles", []):
    print(f"{c['group']}|{c['port']}|{c['speed']}|{c['listen_port']}")
PYEOF2
    while IFS='|' read -r g port speed lport; do
        [ -n "${g:-}" ] || continue
        start_bg "serial-$g" "$LG_VENV/bin/python3" "$HERE/serial_relay.py" --listen "$LG_BIND:$lport" \
            --port "$port" --speed "$speed" --log "$LOGDIR/serial-$g.log"
    done < "$HP_LG_STATE/run/serial-relays.txt"
    [ -s "$HP_LG_STATE/run/serial-relays.txt" ] || say "no console on this machine's USB (no serial relay started)"
    say "waiting for the coordinator at $LG_BIND:$LG_COORD_PORT"
    for _ in $(seq 1 50); do lg places >/dev/null 2>&1 && break; sleep 0.2; done
    lg places >/dev/null || { say "the coordinator does not answer (see $LOGDIR/coordinator.log)"; exit 1; }
    sleep 2
    cmd_places
    say "instance up: coordinator $LG_BIND:$LG_COORD_PORT, exporter $LG_NAME at $LG_ADDRESS, ACR relay $LG_BIND:$ACR_RELAY_PORT, serial relays: $(cut -d'|' -f1,4 "$HP_LG_STATE/run/serial-relays.txt" 2>/dev/null | tr '\n' ' ')"
    say "labgrid has no authentication: bind + firewall are the protection — see 'instance.sh firewall'"
}

cmd_places() {
    LG_CMD="$LG_VENV/bin/labgrid-client -x $LG_BIND:$LG_COORD_PORT" "$LG_VENV/bin/python3" - "$HP_LG_STATE" <<'EOF'
import json, os, subprocess, sys
lg = os.environ["LG_CMD"].split()
d = json.load(open(sys.argv[1].rstrip("/") + "/places.json"))
for p in d["places"]:
    r = subprocess.run(lg + ["-p", p["name"], "create"], capture_output=True, text=True)
    if r.returncode == 0:
        print(f"place {p['name']}: created")
    elif "already exists" in r.stdout + r.stderr:
        print(f"place {p['name']}: exists")
    else:
        raise SystemExit(f"place {p['name']}: {r.stdout}{r.stderr}".strip())
    for m in p["matches"]:
        r = subprocess.run(lg + ["-p", p["name"], "add-match", m], capture_output=True, text=True)
        if r.returncode != 0 and "exists" not in r.stdout + r.stderr:
            raise SystemExit(f"place {p['name']} match {m}: {r.stdout}{r.stderr}".strip())
    if not p["matches"]:
        print(f"  (placeholder, no match) {p['comment'][:100]}")
EOF
}

cmd_status() {
    say "processes (tmux $SESSION or pid files under $HP_LG_STATE/run):"
    for n in coordinator exporter relay $(cut -d'|' -f1 "$HP_LG_STATE/run/serial-relays.txt" 2>/dev/null | sed 's/^/serial-/'); do
        pids=$(pids_of "$n" | tr '\n' ' ')
        say "  $n: ${pids:-NOT RUNNING}"
    done
    if lg places >/dev/null 2>&1; then
        say "resources:"; lg resources | sed 's/^/  /'
        say "places:"; lg places | sed 's/^/  /'
        say "who:"; lg who | sed 's/^/  /'
    else
        say "the coordinator at $LG_BIND:$LG_COORD_PORT does not answer"
    fi
}

cmd_stop() {
    say "stopping exactly this instance's processes"
    if command -v tmux >/dev/null 2>&1 && tmux has-session -t "$SESSION" 2>/dev/null; then
        tmux kill-session -t "$SESSION" && say "tmux session $SESSION killed"
    fi
    for f in "$HP_LG_STATE"/run/serial-*.pid "$HP_LG_STATE"/run/relay.pid "$HP_LG_STATE"/run/exporter.pid "$HP_LG_STATE"/run/coordinator.pid; do
        [ -f "$f" ] || continue
        n=$(basename "$f" .pid)
        pid=$(cat "$f")
        if kill -0 "$pid" 2>/dev/null; then kill "$pid" && say "stopped $n (pid $pid)"; fi
        rm -f "$f"
    done
    say "stopped. The config and places stay in $HP_LG_STATE; 'instance.sh start' brings it back"
}

cmd_firewall() {
    apply=0; [ "${1:-}" = "--apply" ] && apply=1
    hosts=$LG_OPS_HOSTS
    if [ "$LG_BIND" = 127.0.0.1 ]; then
        echo "# labgrid has no authentication. This instance binds $LG_BIND: nothing leaves the machine"
        echo "# (slirp VMs reach it as 10.0.2.2 = local); no rule is needed and none would help — ops hosts"
        echo "# cannot reach a loopback-bound instance. To serve the LAN or a VM bridge, start it with"
        echo "# LG_BIND=<that address> and apply the rules printed for that case:"
    else
        echo "# labgrid has no authentication. Allowlist for the instance on $LG_NAME:"
    fi
    echo "#   sources: CI VM subnet '${LG_VM_SUBNET:-<none: slirp VMs are local>}' and ops hosts [$hosts]"
    echo "#   targets: coordinator $LG_BIND:$LG_COORD_PORT, ACR relay $LG_BIND:$ACR_RELAY_PORT,"
    echo "#            and the ser2net ports labgrid picks at acquire time (32768-60999) on $LG_ADDRESS"
    rules=()
    for src in $hosts ${LG_VM_SUBNET:+$LG_VM_SUBNET}; do
        rules+=("ufw allow from $src to $LG_BIND port $LG_COORD_PORT proto tcp comment 'labgrid coordinator'")
        rules+=("ufw allow from $src to $LG_BIND port $ACR_RELAY_PORT proto tcp comment 'labgrid ACR relay (read-only)'")
    done
    [ -n "$LG_VM_SUBNET" ] && rules+=("ufw allow from $LG_VM_SUBNET to $LG_ADDRESS port 32768:60999 proto tcp comment 'labgrid ser2net (RFC2217 console)'")
    # the TCP serial relays of console rows: fixed ports, from the generated places.json
    if [ -f "$HP_LG_STATE/places.json" ]; then
        for lport in $("$LG_VENV/bin/python3" -c 'import json,sys; print(" ".join(str(c["listen_port"]) for c in json.load(open(sys.argv[1])).get("consoles", [])))' "$HP_LG_STATE/places.json" 2>/dev/null); do
            for src in $hosts ${LG_VM_SUBNET:+$LG_VM_SUBNET}; do
                rules+=("ufw allow from $src to $LG_BIND port $lport proto tcp comment 'labgrid serial relay (console)'")
            done
        done
    fi
    printf '  %s\n' "${rules[@]}"
    echo "#  default policy must be deny-incoming for an allowlist to mean anything: 'ufw status verbose' shows it;"
    echo "#  this script never changes the default."
    if [ $apply = 1 ]; then
        [ "$(id -u)" = 0 ] || { say "--apply needs root (ufw writes the kernel ruleset)"; exit 2; }
        command -v ufw >/dev/null || { say "ufw is not installed here; apply the rules above with the host's firewall tool"; exit 2; }
        for r in "${rules[@]}"; do
            say "ROOT: $r"
            eval "$r"
        done
        ufw status numbered
    fi
}

cmd_check() {
    need_venv
    "$LG_VENV/bin/python3" "$HERE/detect.py" --address "${LG_ADDRESS:-$(hostname)}" --name "$LG_NAME" \
        --relay-port "$ACR_RELAY_PORT" --serial-relay-port "$SERIAL_RELAY_PORT" --check "$HP_LG_STATE/env.yaml"
}

case "${1:-}" in
    start) cmd_start ;;
    status) cmd_status ;;
    stop) cmd_stop ;;
    places) cmd_places ;;
    firewall) shift; cmd_firewall "$@" ;;
    check) cmd_check ;;
    *) sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
