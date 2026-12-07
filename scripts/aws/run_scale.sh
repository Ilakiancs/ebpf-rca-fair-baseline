#!/bin/bash
# Cost-scaling test (results-aws-scale/PREREG.md, OSF https://osf.io/krxqt). Run on the single
# c6i.2xlarge node as root, after
#   TYPE=c6i.2xlarge K3S_SERVER_ARGS="--kubelet-arg=max-pods=500 --kube-controller-manager-arg=node-cidr-mask-size=22" \
#     scripts/aws/cluster.sh up 1 && ... cluster.sh setup
# Deploys Online Boutique v0.10.7 with 30 Locust users, records the node, then runs the eight
# collection modes at 0, 100, 200 and 400 idle pods, 3 repeats of 60 s (96 runs, about 2.5 h).
set -euo pipefail
OUT=/pilot/results-aws-scale
mkdir -p "$OUT" /pilot/results
TAG=v0.10.7 USERS=30 /pilot/scripts/deploy-app.sh
{
  echo "node: $(cat /sys/devices/virtual/dmi/id/product_name 2>/dev/null || echo unknown), $(nproc) vCPU, $(free -g | awk '/Mem/{print $2}') GiB"
  echo "kernel: $(uname -r)"
  echo "k3s: $(k3s --version | head -1)"
  echo "max pods: $(k3s kubectl get node -o jsonpath='{.items[0].status.capacity.pods}')"
  echo "pod CIDR: $(k3s kubectl get node -o jsonpath='{.items[0].spec.podCIDR}')"
  echo "online boutique: v0.10.7, 30 users"
  echo "started: $(date -u +%FT%TZ)"
} > "$OUT/node.txt"
IDLE_LEVELS="0 100 200 400" REPEATS=3 DUR=60 OUT="$OUT" /pilot/scripts/run_overhead2.sh
echo "finished: $(date -u +%FT%TZ)" >> "$OUT/node.txt"
