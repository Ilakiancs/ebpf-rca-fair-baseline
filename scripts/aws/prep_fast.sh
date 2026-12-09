#!/bin/bash
# Blocks P and Q (results-aws-fast/PREREG.md, results-aws-active/PREREG.md; OUT=/pilot/results-aws-active for Q). Run on the server node as root after place.sh. Gives every
# network namespace created from now on its own TCP hash table on every node
# (net.ipv4.tcp_child_ehash_entries, which applies only to namespaces created after it is set), then
# recreates every pod in default so that the application runs in such namespaces, and records it.
set -euo pipefail
K="k3s kubectl"
ENTRIES=${ENTRIES:-1024}
OUT=${OUT:-/pilot/results-aws-fast}
SSH="ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10"
mkdir -p "$OUT"
mapfile -t NODE_IPS < <($K get nodes -o jsonpath='{range .items[*]}{.status.addresses[?(@.type=="InternalIP")].address}{"\n"}{end}')
for ip in "${NODE_IPS[@]}"; do $SSH "root@$ip" sysctl -qw net.ipv4.tcp_child_ehash_entries="$ENTRIES"; done
set_at=$(date -u +%FT%TZ)
sleep 2
for d in $($K get deploy -n default -o name); do $K rollout restart "$d" -n default >/dev/null; done
for d in $($K get deploy -n default -o name); do $K rollout status "$d" -n default --timeout=600s >/dev/null; done
$K wait --for=condition=Ready pod --all -n default --timeout=600s >/dev/null
# Every pod must have started after the setting.
for _ in $(seq 60); do  # old pods may still be terminating
  old=$($K get pods -n default -o json | jq -r --arg t "$set_at" '.items[] | select(.status.startTime < $t) | .metadata.name')
  [ -z "$old" ] && break
  sleep 2
done
[ -z "$old" ] || { echo "pods older than the setting: $old" >&2; exit 1; }
{
  echo "tcp_child_ehash_entries=$ENTRIES on ${#NODE_IPS[@]} nodes, set at $set_at; all pods in default recreated"
  for ip in "${NODE_IPS[@]}"; do
    echo "node $ip: $($SSH "root@$ip" 'uname -r; nproc; dmesg | awk "/TCP established hash table/ && !f {print; f=1}"' | tr '\n' ' ')"
  done
  $K get pods -n default -o custom-columns=POD:.metadata.labels.app,NODE:.spec.nodeName,START:.status.startTime --no-headers | sort
} | tee "$OUT/prep.txt"
