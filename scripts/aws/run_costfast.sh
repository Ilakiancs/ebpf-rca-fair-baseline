#!/bin/bash
# Cost of 100 ms socket polling against CO-RE eBPF across pods and traffic (Block S,
# results-aws-costfast/PREREG.md). Run on one c6i.2xlarge node as root, after
#   TYPE=c6i.2xlarge K3S_SERVER_ARGS="--kubelet-arg=max-pods=500 --kube-controller-manager-arg=node-cidr-mask-size=22" \
#     scripts/aws/cluster.sh up 1 && scripts/aws/cluster.sh setup
#
# Sets net.ipv4.tcp_child_ehash_entries before any pod exists (and recreates every pod if some do), so
# every pod namespace has its own TCP hash table. Then Online Boutique v0.10.7 with 30 Locust users, plus
# IDLE_LEVELS idle pods and an in-cluster HTTP load (fortio, keep-alive, 32 connections) at QPS_LEVELS
# requests per second. Each mode runs alone for DUR s in every cell, REPEATS times: within a repeat the
# pod levels run in random order, within a pod level the load levels, within a load level the modes.
set -euo pipefail
PILOT=/pilot
OUT=${OUT:-$PILOT/results-aws-costfast}
IDLE_LEVELS=${IDLE_LEVELS:-"0 100 200 400"}
QPS_LEVELS=${QPS_LEVELS:-"0 8000 32000"}
MODES=${MODES:-"ebpf_core1 sockdiag1 sockdiag01"}
REPEATS=${REPEATS:-3}
DUR=${DUR:-60}
SETTLE=${SETTLE:-10}
CHILD=${CHILD:-1024}
FORTIO=${FORTIO:-fortio/fortio:latest}
SEED=${SEED:-20261209}
K="k3s kubectl"
mkdir -p "$OUT/runs" /pilot/results
for b in core_collector sockdiag; do
  [ -x "$PILOT/collector/core/build/$b" ] || { echo "build $b first: make -C $PILOT/collector/core"; exit 1; }
done

wait_ready() {  # every pod in default Running and ready, none terminating
  for _ in $(seq 1 900); do
    bad=$($K get pods -n default --no-headers 2>/dev/null | awk '{split($2, r, "/")} r[1] != r[2] || $3 != "Running"' | wc -l)
    [ "$bad" -eq 0 ] && return 0
    sleep 2
  done
  echo "pods did not become ready"; exit 1
}

# Per-namespace TCP hash tables, before the application's pods are created.
if [ "$(sysctl -n net.ipv4.tcp_child_ehash_entries)" != "$CHILD" ]; then
  sysctl -qw net.ipv4.tcp_child_ehash_entries="$CHILD"
  echo "tcp_child_ehash_entries=$CHILD set at $(date -u +%FT%TZ)" >> "$OUT/prep.txt"
  if $K get pods -n default --no-headers 2>/dev/null | grep -q .; then
    $K delete pods -n default --all --wait=false >/dev/null; sleep 20; wait_ready
  fi
fi
if ! $K get deploy frontend >/dev/null 2>&1; then
  TAG=v0.10.7 USERS=30 "$PILOT/scripts/deploy-app.sh"
fi
$K apply -f - >/dev/null <<YAML
apiVersion: apps/v1
kind: Deployment
metadata: {name: echo, namespace: default}
spec:
  replicas: 1
  selector: {matchLabels: {app: echo}}
  template:
    metadata: {labels: {app: echo}}
    spec:
      containers:
      - {name: fortio, image: $FORTIO, args: ["server"], ports: [{containerPort: 8080}]}
---
apiVersion: v1
kind: Service
metadata: {name: echo, namespace: default}
spec: {selector: {app: echo}, ports: [{port: 8080, targetPort: 8080}]}
YAML
$K rollout status deploy/echo --timeout=300s >/dev/null
wait_ready
{
  echo "node: $(cat /sys/devices/virtual/dmi/id/product_name 2>/dev/null || echo unknown), $(nproc) vCPU, $(free -g | awk '/Mem/{print $2}') GiB"
  echo "kernel: $(uname -r)"
  echo "k3s: $(k3s --version | head -1)"
  echo "max pods: $($K get node -o jsonpath='{.items[0].status.capacity.pods}')"
  echo "online boutique: v0.10.7, 30 users"
  echo "fortio: $FORTIO $(k3s crictl images --digests 2>/dev/null | awk '/fortio/ {print $3; exit}')"
  echo "tcp ehash at boot: $(dmesg | awk '/TCP established hash table/ && !f {print; f=1}')"
  echo "tcp_child_ehash_entries: $(sysctl -n net.ipv4.tcp_child_ehash_entries)"
  echo "oldest pod in default created: $($K get pods -n default -o jsonpath='{range .items[*]}{.metadata.creationTimestamp}{"\n"}{end}' | sort | head -1)"
  echo "started: $(date -u +%FT%TZ)"
} > "$OUT/node.txt"

sysctl -qw kernel.bpf_stats_enabled=1
cleanup() {
  sysctl -qw kernel.bpf_stats_enabled=0
  $K delete deploy load idle --ignore-not-found >/dev/null
}
trap cleanup EXIT
fe=$($K get svc frontend -n default -o jsonpath='{.spec.clusterIP}')
pause_ref=$(k3s crictl images | awk '/mirrored-pause/ && !f {print $1":"$2; f=1}')

set_load() {  # extra HTTP load at $1 requests per second (0: none)
  if [ "$1" -eq 0 ]; then
    $K delete deploy load --ignore-not-found >/dev/null
    $K wait --for=delete pod -l app=load --timeout=120s >/dev/null 2>&1 || true
    return
  fi
  $K apply -f - >/dev/null <<YAML
apiVersion: apps/v1
kind: Deployment
metadata: {name: load, namespace: default}
spec:
  replicas: 1
  selector: {matchLabels: {app: load}}
  template:
    metadata: {labels: {app: load}}
    spec:
      terminationGracePeriodSeconds: 0
      containers:
      - name: fortio
        image: $FORTIO
        args: ["load", "-qps", "$1", "-c", "32", "-t", "0", "-quiet", "http://echo.default.svc:8080/echo"]
YAML
  $K rollout status deploy/load --timeout=300s >/dev/null
}

set_idle() {  # scale the idle deployment to $1 pods and wait until they are all running
  $K apply -f - >/dev/null <<YAML
apiVersion: apps/v1
kind: Deployment
metadata: {name: idle, namespace: default}
spec:
  replicas: $1
  selector: {matchLabels: {app: idle}}
  template:
    metadata: {labels: {app: idle}}
    spec:
      terminationGracePeriodSeconds: 0
      containers:
      - name: pause
        image: $pause_ref
        imagePullPolicy: Never
        resources: {requests: {cpu: 1m, memory: 4Mi}}
YAML
  wait_ready
}

busy() { awk '/^cpu /{t=0; for(i=2;i<=NF;i++) t+=$i; idle=$5+$6; print t-idle, t}' /proc/stat; }
ctxt() { awk '/^ctxt/{print $2}' /proc/stat; }
socks() {  # established TCP sockets summed over every pod namespace (counted after the measured window)
  python3 - <<'PY'
import subprocess, sys
sys.path.insert(0, "/pilot/collector")
import collector as col
pods, n = col.list_pods(), 0
for uid, cg in col.find_pod_cgroups().items():
    pid = col.any_pid(cg) if uid in pods else None
    if pid:
        out = subprocess.run(["nsenter", "-t", str(pid), "-n", "ss", "-Htn", "state", "established"],
                             capture_output=True, text=True).stdout
        n += len(out.splitlines())
print(n)
PY
}

measure() {  # measure <mode> <dir>; writes cost.json, latency.txt and the run fields to $dir/base.json
  local mode=$1 dir=$2
  mkdir -p "$dir"
  sleep "$SETTLE"
  ( end=$(( $(date +%s) + DUR )); while [ "$(date +%s)" -lt "$end" ]; do
      curl -o /dev/null -s -m 5 -w '%{time_total} %{http_code}\n' "http://$fe/" || echo "5 000"
      sleep 0.2
    done ) > "$dir/latency.txt" &
  local probe=$!
  read -r b0 t0 < <(busy); local c0 s0; c0=$(ctxt); s0=$(date +%s.%N)
  python3 "$PILOT/collector/overhead_load.py" "$mode" "$DUR" > "$dir/cost.json"
  read -r b1 t1 < <(busy); local c1 s1; c1=$(ctxt); s1=$(date +%s.%N)
  wait "$probe" || true
  local pods; pods=$($K get pods -n default --no-headers | wc -l)
  jq -n --argjson pods "$pods" --argjson busy "$(( b1 - b0 ))" --argjson total "$(( t1 - t0 ))" \
     --argjson ctxt "$(( c1 - c0 ))" --argjson secs "$(awk -v a="$s0" -v b="$s1" 'BEGIN {print b - a}')" \
     --argjson child "$(sysctl -n net.ipv4.tcp_child_ehash_entries)" --argjson socks "$(socks)" \
     --slurpfile cost "$dir/cost.json" \
     '{pods: $pods, child_ehash: $child, pod_sockets: $socks, node_busy_frac: ($busy / $total), ctxt_per_s: ($ctxt / $secs), cost: $cost[0]}' \
     > "$dir/base.json"
}

done_already() { ls -d "$1"/*_"$2" >/dev/null 2>&1 && [ -s "$(ls -d "$1"/*_"$2" | head -1)/run.json" ]; }
shuffled() { printf '%s\n' $1 | shuf --random-source=<(yes "$SEED$2"); }

plan=()
for r in $(seq 1 "$REPEATS"); do
  for p in $(shuffled "$IDLE_LEVELS" "r$r"); do
    for q in $(shuffled "$QPS_LEVELS" "r$r p$p"); do
      for m in $(shuffled "$MODES" "r$r p$p q$q"); do plan+=("$m $r $p $q"); done
    done
  done
done
n=${#plan[@]}; i=0; cur_p=-1; cur_q=-1
for item in "${plan[@]}"; do
  set -- $item; mode=$1; rep=$2; idle=$3; qps=$4; i=$((i + 1))
  tag="${mode}_p${idle}_q${qps}_r${rep}"
  if done_already "$OUT/runs" "$tag"; then echo "[$i/$n] done already: $tag"; continue; fi
  [ "$(sysctl -n net.ipv4.tcp_child_ehash_entries)" = "$CHILD" ] || { echo "tcp_child_ehash_entries changed"; exit 1; }
  if [ "$idle" != "$cur_p" ]; then echo "idle pods $idle"; set_load 0; cur_q=-1; set_idle "$idle"; cur_p=$idle; sleep 30; fi
  if [ "$qps" != "$cur_q" ]; then echo "load $qps req/s"; set_load "$qps"; cur_q=$qps; sleep 30; fi
  dir="$OUT/runs/$(date +%Y%m%d-%H%M%S)_$tag"
  echo "[$i/$n] $(basename "$dir")"
  measure "$mode" "$dir"
  jq --arg mode "$mode" --argjson rep "$rep" --argjson idle "$idle" --argjson qps "$qps" \
     '{mode: $mode, repeat: $rep, idle: $idle, qps: $qps} + .' "$dir/base.json" > "$dir/run.json"
done
set_load 0
set_idle 0
echo "finished: $(date -u +%FT%TZ)" >> "$OUT/node.txt"
echo "Done."
