#!/bin/bash
# Run on the Mac. Installs Lima if needed, creates the "ebpf-pilot" VM and checks eBPF works inside it.
set -euo pipefail
PILOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VM=ebpf-pilot

free_gb=$(df -g "$HOME" | awk 'NR==2 {print $4}')
if [ "$free_gb" -lt 15 ]; then
  echo "Only ${free_gb} GB free on this Mac. Free at least 15 GB before creating the VM." >&2
  exit 1
fi

command -v limactl >/dev/null || brew install lima

sed "s#__PILOT_DIR__#${PILOT_DIR}#" "$PILOT_DIR/lima/ebpf-pilot.yaml.tmpl" > "$PILOT_DIR/lima/ebpf-pilot.yaml"

if ! limactl list -q | grep -qx "$VM"; then
  limactl create --name "$VM" --tty=false "$PILOT_DIR/lima/ebpf-pilot.yaml"
fi
limactl start "$VM"

echo "--- checks inside the VM ---"
limactl shell "$VM" -- bash -c '
  set -e
  uname -r
  test -f /sys/kernel/btf/vmlinux && echo "BTF: ok"
  stat -fc %T /sys/fs/cgroup | grep -q cgroup2 && echo "cgroup v2: ok"
  cat /proc/pressure/cpu >/dev/null && echo "PSI: ok"
  bpftrace --version
  sudo bpftrace -e "BEGIN { printf(\"bpftrace: ok\n\"); exit(); }"
  grep prev_state /sys/kernel/tracing/events/sched/sched_switch/format 2>/dev/null || sudo grep prev_state /sys/kernel/tracing/events/sched/sched_switch/format
  sudo k3s kubectl get nodes
'
echo "VM ready. Next: limactl shell $VM -- sudo /pilot/scripts/deploy-app.sh"
