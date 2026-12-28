#!/usr/bin/env bash
# vm_cells.sh — the known-green cells, run INSIDE the ephemeral VM against the host's boards.
#
# Sent in by tools/labgrid/run_cells.sh over ssh (bash -s); never run on the
# host itself.  One signed lease for the whole run: the composite place is
# acquired once, flock first (the AB-BA discipline holds inside the VM too:
# its lock file is its own), and released on every exit path.
#
#   cell 1  suites/test_nucula_console_parse.py            plain, no hardware
#   cell 2  suites/test_t6_nucula_wallet_console.py --hil  console up, self-tests,
#           crypto bench, wallet state — pytest under tmux, as always
#   cell 3  bench/nucula_acr_read.py                       board presents a URL, the ACR reads it
#   cell 4  micronuts (WITH_MICRONUTS=1): build + cargo +stable test -p cashu-core-lite
#           -p micronuts-mint against an in-VM mint (audit adapter, in-memory)
#           — never --workspace (micronuts AGENTS.md)
#
# Environment: LG_COORDINATOR, LG_USERNAME (the lease), PLACE (default nfc-bench),
# REPO_DIR (default /opt/cashu-nfc-matrix), OUT (evidence dir), RUN_ID.
set -uo pipefail

: "${LG_COORDINATOR:?}" "${LG_USERNAME:?}" "${OUT:?}" "${RUN_ID:?}"
PLACE=${PLACE:-nfc-bench}
REPO_DIR=${REPO_DIR:-/opt/cashu-nfc-matrix}
LOCK=/tmp/amperstrand-bench.lock
export PATH=/opt/bench/bin:$PATH
cd "$REPO_DIR" || exit 2
mkdir -p "$OUT"
touch "$OUT/.start"   # results/ of THIS run are the hil-* dirs newer than this

step() { echo "=== [$(date -u +%FT%TZ)] $*"; }
rc_of() { echo "rc=${PIPESTATUS[0]}" | tee -a "$OUT/verdicts.txt"; }

step "acquire $PLACE as '$LG_USERNAME' from $(hostname) via $LG_COORDINATOR (flock before labgrid)"
if ! flock "$LOCK" -c "labgrid-client -p $PLACE acquire" 2>&1 | tee "$OUT/acquire.txt"; then
    echo "ACQUIRE FAILED — no cell runs" | tee -a "$OUT/verdicts.txt"
    exit 4
fi
release() { flock "$LOCK" -c "labgrid-client -p $PLACE release" 2>&1 | tee "$OUT/release.txt"; }
trap release EXIT
labgrid-client -p "$PLACE" env > "$OUT/env-acquired.yaml" 2>&1
labgrid-client who 2>&1 | tee "$OUT/who.txt"

if [ "$PLACE" = nfc-bench ]; then
    if ! eval "$(python3 tools/labgrid/apply_env.py < "$OUT/env-acquired.yaml")"; then
        echo "ENV FAILED — the place does not carry both boards" | tee -a "$OUT/verdicts.txt"
        exit 3
    fi
    echo "NUCULA_CONSOLE_PORT=$NUCULA_CONSOLE_PORT ACR_RELAY=$ACR_RELAY" | tee "$OUT/ports.txt"
    export NUCULA_CONSOLE_PORT ACR_RELAY
    NUCULA_PLACE=$PLACE
else
    NUCULA_PLACE=nucula-c3
fi
export NUCULA_PLACE

step "cell 1 (plain): suites/test_nucula_console_parse.py"
python3 -m pytest suites/test_nucula_console_parse.py -q 2>&1 | tee "$OUT/cell1-plain-parse.log"
echo "cell1 $(rc_of)"

step "cell 2 (pytest under tmux, --hil): suites/test_t6_nucula_wallet_console.py"
tmux kill-session -t t6 2>/dev/null || true
rm -f "$OUT/cell2-t6.rc"
tmux new-session -d -s t6 "cd '$REPO_DIR' && python3 -m pytest suites/test_t6_nucula_wallet_console.py --hil -q > '$OUT/cell2-t6.log' 2>&1; echo \$? > '$OUT/cell2-t6.rc'"
while [ ! -f "$OUT/cell2-t6.rc" ]; do sleep 3; done
tail -n 6 "$OUT/cell2-t6.log"
echo "cell2 rc=$(cat "$OUT/cell2-t6.rc")" | tee -a "$OUT/verdicts.txt"
find results -maxdepth 1 -type d -name 'hil-*' -newer "$OUT/.start" -exec cp -a {} "$OUT/" \; 2>/dev/null || true

step "cell 3: bench/nucula_acr_read.py — the board presents a URL, the ACR reads it"
python3 bench/nucula_acr_read.py --url "https://example.com/?p=hp-labgrid-$RUN_ID" 2>&1 | tee "$OUT/cell3-acr-read.log"
echo "cell3 $(rc_of)"
grep -E "URL on the tag|VERDICT" "$OUT/cell3-acr-read.log" | tee "$OUT/cell3-url.txt" || true

if [ "${WITH_MICRONUTS:-0}" = 1 ]; then
    step "cell 4 (micronuts): build, start an in-VM mint (adapter, in-memory), cargo +stable test -p cashu-core-lite -p micronuts-mint"
    [ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"
    if [ ! -d /opt/micronuts/.git ]; then git clone -q https://github.com/Amperstrand/micronuts /opt/micronuts; fi
    git -C /opt/micronuts log -n 1 --format='micronuts %H %s' | tee "$OUT/cell4-micronuts-commit.txt"
    ( cd /opt/micronuts || exit 2
      t0=$(date +%s)
      cargo +stable build -p micronuts-audit-adapter -p micronuts-mint 2>&1 | tail -n 3
      echo "cell4 build wall: $(( $(date +%s) - t0 )) s" | tee -a "$OUT/verdicts.txt"
      MICRONUTS_ADAPTER_BIND=0.0.0.0 MICRONUTS_ADAPTER_PORT=3338 \
        ./target/debug/micronuts-audit-adapter > "$OUT/cell4-mint-adapter.log" 2>&1 &
      MINT=$!
      sleep 3
      curl -s --max-time 5 http://127.0.0.1:3338/v1/info | head -c 400 | tee "$OUT/cell4-mint-info.txt" || true
      echo
      t0=$(date +%s)
      cargo +stable test -p cashu-core-lite -p micronuts-mint 2>&1 | tail -n 25 | tee "$OUT/cell4-micronuts-test.log"
      echo "cell4 test wall: $(( $(date +%s) - t0 )) s" | tee -a "$OUT/verdicts.txt"
      kill "$MINT" 2>/dev/null || true )
fi

step "cells done; releasing $PLACE"
trap - EXIT
release
echo "RELEASED $(date -u +%FT%TZ)" | tee -a "$OUT/verdicts.txt"
