#!/bin/bash
# Run on each AWS node as root (Ubuntu 24.04, x86_64). Installs what the experiments need: the
# collectors' dependencies (bpftrace, bpftool, clang/libbpf for the CO-RE collector), fault tools
# (stress-ng, iproute2/tc, fio) and builds collector/core. k3s is installed by cluster.sh.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq bpftrace "linux-tools-$(uname -r)" linux-tools-common stress-ng fio jq bc \
  clang llvm libbpf-dev libelf-dev zlib1g-dev gcc make pkg-config python3 iproute2 >/dev/null
make -C /pilot/collector/core OUT=build >/dev/null
# The kernel BTF check and PSI are what the collectors rely on.
test -f /sys/kernel/btf/vmlinux
cat /proc/pressure/cpu >/dev/null
bpftrace -e 'BEGIN { printf("bpftrace ok\n"); exit(); }'
echo "node ready: $(uname -r)"
