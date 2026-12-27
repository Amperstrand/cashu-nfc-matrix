#!/usr/bin/env bash
# run_cells.sh — one ephemeral VM against this host's labgrid instance: the cells, the evidence, the release.
#
# The repeatable entry point.  On the machine that owns the boards, with
# tools/labgrid/instance.sh running:
#
#   tools/labgrid/run_cells.sh                       # the three board cells
#   tools/labgrid/run_cells.sh --with-micronuts      # + the micronuts cell (rustup in the VM: slow)
#   tools/labgrid/run_cells.sh --place phone         # any place of this instance
#   tools/labgrid/run_cells.sh --keep                # keep the VM's disk and serial log
#
# What it does, in order: boots one throwaway Debian 13 cloud VM (QEMU/KVM,
# user-mode networking — the VM reaches this host as 10.0.2.2 and nothing is
# passed through), provisions it once (venv with labgrid + pyserial + pytest,
# clone of the repository at --ref), sends in tools/labgrid/vm_cells.sh which
# acquires the place under one signed lease, runs the cells, and releases on
# every exit path; pulls the evidence back; powers the VM off and deletes its
# disk.  Every wall time and every verdict line is written under --evidence.
#
# Boot time = qemu start → first ssh answer.  Provision time = first ssh → the
# venv and the clone are ready.  Job wall times are in the VM's verdicts.txt.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
HP_LG_STATE=${HP_LG_STATE:-/scratch/amperstrand/labgrid}
LG_ADDRESS=${LG_ADDRESS:-127.0.0.1}
LG_BIND=${LG_BIND:-127.0.0.1}
LG_COORD_PORT=${LG_COORD_PORT:-20408}
LG_REF=${LG_REF:-ci/hp-labgrid}
LG_REPO_URL=${LG_REPO_URL:-https://github.com/Amperstrand/cashu-nfc-matrix}
# The signed lease (house convention).  NO SLASH in it: labgrid 26.0 records the
# acquirer as "<host>/<user>" and splits on "/", so a slash breaks every later
# client command on that coordinator (found 2026-12-27, tools/labgrid/tests).
LG_USERNAME=${LG_USERNAME:-cashu-nfc-matrix#309~est=2h~hp-labgrid}
VM_IMAGE=${VM_IMAGE:-$HP_LG_STATE/images/debian-13-genericcloud-amd64.qcow2}
VM_IMAGE_URL=${VM_IMAGE_URL:-https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2}
VM_SSH_PORT=${VM_SSH_PORT:-2222}
VM_MEM=${VM_MEM:-4096}
VM_SMP=${VM_SMP:-4}
PLACE=${PLACE:-nfc-bench}
WITH_MICRONUTS=${WITH_MICRONUTS:-0}
KEEP=0
EVIDENCE=${EVIDENCE:-$REPO/evidence/2026-12-27-hp-labgrid/runs/$(date -u +%Y%m%dT%H%M%SZ)}

while [ $# -gt 0 ]; do
    case "$1" in
        --ref) LG_REF=$2; shift 2 ;;
        --with-micronuts) WITH_MICRONUTS=1; shift ;;
        --keep) KEEP=1; shift ;;
        --place) PLACE=$2; shift 2 ;;
        --evidence) EVIDENCE=$2; shift 2 ;;
        --image) VM_IMAGE=$2; shift 2 ;;
        *) echo "unknown argument $1" >&2; exit 2 ;;
    esac
done

# labgrid-client's own strategy-state variables
unset LG_STATE LG_INITIAL_STATE

say() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }
RUN_ID=$(date -u +%Y%m%dT%H%M%SZ)
RUN=$HP_LG_STATE/runs/$RUN_ID
VM_OUT=/tmp/hp-cells-$RUN_ID
mkdir -p "$EVIDENCE" "$RUN" "$HP_LG_STATE/images"
SSH="ssh -p $VM_SSH_PORT -i $HP_LG_STATE/vm_id_ed25519 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 bench@127.0.0.1"

# ---------------------------------------------------------------- checks
for t in qemu-system-x86_64 qemu-img ssh; do command -v "$t" >/dev/null || { say "missing $t"; exit 2; }; done
MKISO=$(command -v xorriso || command -v genisoimage || command -v mkisofs || true)
[ -n "$MKISO" ] || { say "missing xorriso/genisoimage/mkisofs (the cloud-init seed)"; exit 2; }
lg() { "$HP_LG_STATE/venv/bin/labgrid-client" -x "$LG_BIND:$LG_COORD_PORT" "$@"; }
[ -x "$HP_LG_STATE/venv/bin/labgrid-client" ] || { say "no venv at $HP_LG_STATE/venv — run tools/labgrid/instance.sh start first"; exit 2; }
lg places >/dev/null || { say "the labgrid instance at $LG_BIND:$LG_COORD_PORT does not answer"; exit 2; }
if [ ! -f "$VM_IMAGE" ]; then
    say "downloading the cloud image to $VM_IMAGE"
    curl -sSL --fail -o "$VM_IMAGE.part" "$VM_IMAGE_URL" && mv "$VM_IMAGE.part" "$VM_IMAGE"
fi
sha256sum "$VM_IMAGE" | tee "$EVIDENCE/image.txt"
if [ ! -f "$HP_LG_STATE/vm_id_ed25519" ]; then
    ssh-keygen -q -t ed25519 -N '' -C "hp-labgrid-vm" -f "$HP_LG_STATE/vm_id_ed25519"
fi
PUB=$(cat "$HP_LG_STATE/vm_id_ed25519.pub")
RUST=""
[ "$WITH_MICRONUTS" = 1 ] && RUST="curl -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain stable --profile minimal"

# ---------------------------------------------------------------- the VM
qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$RUN/overlay.qcow2" 20G
cat > "$RUN/user-data" <<EOF
#cloud-config
hostname: hp-bench-vm
manage_etc_hosts: true
ssh_pwauth: false
package_update: true
packages: [python3-venv, python3-pip, git, tmux, curl]
users:
  - name: bench
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    ssh_authorized_keys: ["$PUB"]
write_files:
  - path: /opt/bench-provision.sh
    permissions: '0755'
    content: |
      #!/bin/bash
      set -euo pipefail
      python3 -m venv /opt/bench
      /opt/bench/bin/pip install --quiet labgrid pyserial pytest
      git clone -q -b $LG_REF $LG_REPO_URL /opt/cashu-nfc-matrix
      ${RUST:+$RUST}
      chown -R bench:bench /opt/bench /opt/cashu-nfc-matrix   # the cells run as bench, not as root
      date -u +%FT%TZ > /opt/bench-ready
runcmd:
  - [bash, /opt/bench-provision.sh]
EOF
printf 'instance-id: hp-bench-%s\nlocal-hostname: hp-bench-vm\n' "$RUN_ID" > "$RUN/meta-data"
case "$(basename "$MKISO")" in
    xorriso) "$MKISO" -as mkisofs -quiet -o "$RUN/seed.iso" -volid cidata -joliet -rock "$RUN/user-data" "$RUN/meta-data" ;;
    *) "$MKISO" -quiet -o "$RUN/seed.iso" -volid cidata -joliet -rock "$RUN/user-data" "$RUN/meta-data" ;;
esac
KVM="-cpu max"
if [ -w /dev/kvm ]; then KVM="-enable-kvm -cpu host"; else say "WARN: /dev/kvm not writable — running without KVM (slow)"; fi
if ss -ltn 2>/dev/null | grep -q ":$VM_SSH_PORT "; then say "port $VM_SSH_PORT is in use (VM_SSH_PORT)"; exit 2; fi

say "booting $RUN_ID (ref $LG_REF, place $PLACE, lease $LG_USERNAME)"
printf '%s\n' "qemu-system-x86_64 -machine q35 -m $VM_MEM -smp $VM_SMP $KVM -drive file=$RUN/overlay.qcow2,if=virtio,format=qcow2 -drive file=$RUN/seed.iso,if=virtio,media=cdrom,readonly=on -netdev user,id=n0,hostfwd=tcp:127.0.0.1:$VM_SSH_PORT-:22 -device virtio-net-pci,netdev=n0 -display none -serial file:$RUN/serial.log -pidfile $RUN/qemu.pid -daemonize" > "$EVIDENCE/vm-launch.txt"
T0=$(date +%s)
qemu-system-x86_64 -machine q35 -m "$VM_MEM" -smp "$VM_SMP" $KVM \
    -drive file="$RUN/overlay.qcow2",if=virtio,format=qcow2 \
    -drive file="$RUN/seed.iso",if=virtio,media=cdrom,readonly=on \
    -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$VM_SSH_PORT-:22" -device virtio-net-pci,netdev=n0 \
    -display none -serial "file:$RUN/serial.log" -pidfile "$RUN/qemu.pid" -daemonize
cleanup() {
    local pid; pid=$(cat "$RUN/qemu.pid" 2>/dev/null || true)
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        $SSH sudo poweroff >/dev/null 2>&1 || kill "$pid" 2>/dev/null || true
        for _ in $(seq 1 30); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
        kill -9 "$pid" 2>/dev/null || true
    fi
    [ "$KEEP" = 1 ] && say "kept $RUN (overlay, seed, serial log)" || rm -rf "$RUN"
}
trap cleanup EXIT

for _ in $(seq 1 150); do $SSH true >/dev/null 2>&1 && break; sleep 2; done
T_SSH=$(date +%s)
$SSH true 2>/dev/null || { say "the VM never answered ssh (see $RUN/serial.log)"; exit 1; }
say "boot complete: ssh answered after $((T_SSH - T0)) s"
echo "boot_s=$((T_SSH - T0))" | tee "$EVIDENCE/times.txt"
$SSH 'cat /etc/os-release | head -n 2; uname -r; nproc; free -m | sed -n 2p' | tee "$EVIDENCE/vm-identity.txt"

say "waiting for the provision (venv + clone of $LG_REF)"
for _ in $(seq 1 600); do $SSH test -f /opt/bench-ready 2>/dev/null && break; sleep 2; done
T_READY=$(date +%s)
$SSH test -f /opt/bench-ready || { say "the provision did not finish ($RUN/serial.log)"; $SSH 'sudo cat /var/log/cloud-init-output.log | tail -n 20' | tee "$EVIDENCE/cloud-init-tail.txt"; exit 1; }
say "provisioned after another $((T_READY - T_SSH)) s"
echo "provision_s=$((T_READY - T_SSH))" | tee -a "$EVIDENCE/times.txt"
$SSH "cd /opt/cashu-nfc-matrix && git log -n 1 --format='repo %H %s' && /opt/bench/bin/labgrid-client --version 2>&1 | head -n 1; /opt/bench/bin/pip list 2>/dev/null | grep -i -E '^(labgrid|pyserial|pytest) '" | tee "$EVIDENCE/vm-repo.txt"

# ---------------------------------------------------------------- the cells
say "running the cells in the VM (place $PLACE)"
if [ "$LG_BIND" = 127.0.0.1 ]; then VM_COORD="10.0.2.2:$LG_COORD_PORT"; else VM_COORD="$LG_BIND:$LG_COORD_PORT"; fi
set +e
$SSH "LG_COORDINATOR=$VM_COORD LG_USERNAME='$LG_USERNAME' PLACE=$PLACE OUT=$VM_OUT RUN_ID=$RUN_ID WITH_MICRONUTS=$WITH_MICRONUTS bash -s" \
    < "$HERE/vm_cells.sh" 2>&1 | tee "$EVIDENCE/cells.log"
CELLS_RC=${PIPESTATUS[0]}
set -e
echo "cells_rc=$CELLS_RC" | tee -a "$EVIDENCE/times.txt"
$SSH "tar -C /tmp -cf - hp-cells-$RUN_ID" 2>/dev/null | tar -C "$EVIDENCE" -xf - 2>/dev/null || say "WARN: could not pull the VM's evidence dir"
say "evidence in $EVIDENCE"
find "$EVIDENCE" -name verdicts.txt -exec cat {} + 2>/dev/null || true
exit "$CELLS_RC"
