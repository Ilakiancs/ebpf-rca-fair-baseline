#!/bin/bash
# Traffic-rate and hash-table test (results-aws-traffic/PREREG.md). Run on one c6i.2xlarge node as root,
# after
#   TYPE=c6i.2xlarge K3S_SERVER_ARGS="--kubelet-arg=max-pods=500 --kube-controller-manager-arg=node-cidr-mask-size=22" \
#     scripts/aws/cluster.sh up 1 && scripts/aws/cluster.sh setup
#
# Part A: Online Boutique v0.10.7 with 30 Locust users, plus an in-cluster HTTP load (fortio client ->
#   fortio server, keep-alive) at QPS_LEVELS requests per second. Each of the eight collection modes runs
#   alone for DUR s at every level, REPEATS times, levels in random order within a repeat and modes in
#   random order within a level.
# Part B: 200 idle pods, no extra traffic. The sock_diag poller (5 s and 1 s) runs while all pods share
#   the host's TCP hash table (net.ipv4.tcp_child_ehash_entries=0, the default) and while every pod
#   namespace gets its own table (=1024), alternating over PHASES phases; all pods are recreated at each
#   switch, because the setting applies only to namespaces created after it.
set -euo pipefail
PILOT=/pilot
OUT=${OUT:-$PILOT/results-aws-traffic}
QPS_LEVELS=${QPS_LEVELS:-"0 2000 8000 32000"}
REPEATS=${REPEATS:-3}
DUR=${DUR:-60}
SETTLE=${SETTLE:-10}
MODES=${MODES:-"none counters ss5 ss1 sockdiag5 sockdiag1 ebpf ebpf_core"}
B_IDLE=${B_IDLE:-200}
B_CHILD=${B_CHILD:-1024}
PHASES=${PHASES:-"shared child shared child shared child"}
PART=${PART:-AB}
FORTIO=${FORTIO:-fortio/fortio:latest}
K="k3s kubectl"
mkdir -p "$OUT/A" "$OUT/B" /pilot/results
for b in core_collector sockdiag; do
  [ -x "$PILOT/collector/core/build/$b" ] || { echo "build $b first: make -C $PILOT/collector/core"; exit 1; }
done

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
{
  echo "node: $(cat /sys/devices/virtual/dmi/id/product_name 2>/dev/null || echo unknown), $(nproc) vCPU, $(free -g | awk '/Mem/{print $2}') GiB"
  echo "kernel: $(uname -r)"
  echo "k3s: $(k3s --version | head -1)"
  echo "max pods: $($K get node -o jsonpath='{.items[0].status.capacity.pods}')"
  echo "online boutique: v0.10.7, 30 users"
  echo "fortio: $FORTIO $(k3s crictl images --digests 2>/dev/null | awk '/fortio/ {print $3; exit}')"
  echo "tcp ehash at boot: $(dmesg | awk '/TCP established hash table/ && !f {print; f=1}')"
  echo "tcp_child_ehash_entries default: $(sysctl -n net.ipv4.tcp_child_ehash_entries)"
  echo "started: $(date -u +%FT%TZ)"
} > "$OUT/node.txt"

sysctl -qw kernel.bpf_stats_enabled=1
cleanup() {
  sysctl -qw kernel.bpf_stats_enabled=0
  sysctl -qw net.ipv4.tcp_child_ehash_entries=0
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

wait_ready() {  # every pod in default Running and ready, none terminating
  for _ in $(seq 1 900); do
    bad=$($K get pods -n default --no-headers 2>/dev/null | awk '{split($2, r, "/")} r[1] != r[2] || $3 != "Running"' | wc -l)
    [ "$bad" -eq 0 ] && return 0
    sleep 2
  done
  echo "pods did not become ready"; exit 1
}

busy() { awk '/^cpu /{t=0; for(i=2;i<=NF;i++) t+=$i; idle=$5+$6; print t-idle, t}' /proc/stat; }
ctxt() { awk '/^ctxt/{print $2}' /proc/stat; }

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
     --argjson ctxt "$(( c1 - c0 ))" --argjson secs "$(awk -v a="$s0" -v b="$s1" 'BEGIN {print b - a}')" --slurpfile cost "$dir/cost.json" \
     '{pods: $pods, node_busy_frac: ($busy / $total), ctxt_per_s: ($ctxt / $secs), cost: $cost[0]}' > "$dir/base.json"
}

done_already() { ls -d "$1"/*_"$2" >/dev/null 2>&1 && [ -s "$(ls -d "$1"/*_"$2" | head -1)/run.json" ]; }

if [[ $PART == *A* ]]; then
  set_idle 0
  if [ "$(sysctl -n net.ipv4.tcp_child_ehash_entries)" != 0 ]; then
    sysctl -qw net.ipv4.tcp_child_ehash_entries=0
    $K delete pods -n default --all --wait=false >/dev/null; sleep 20; wait_ready
  fi
  plan=()
  for r in $(seq 1 "$REPEATS"); do
    for q in $(printf '%s\n' $QPS_LEVELS | shuf); do
      for m in $(printf '%s\n' $MODES | shuf); do plan+=("$m $r $q"); done
    done
  done
  n=${#plan[@]}; i=0; cur=-1
  for item in "${plan[@]}"; do
    set -- $item; mode=$1; rep=$2; qps=$3; i=$((i + 1))
    tag="${mode}_q${qps}_r${rep}"
    if done_already "$OUT/A" "$tag"; then echo "[A $i/$n] done already: $tag"; continue; fi
    if [ "$qps" != "$cur" ]; then echo "load $qps req/s"; set_load "$qps"; cur=$qps; sleep 30; fi
    dir="$OUT/A/$(date +%Y%m%d-%H%M%S)_$tag"
    echo "[A $i/$n] $(basename "$dir")"
    measure "$mode" "$dir"
    jq --arg mode "$mode" --argjson rep "$rep" --argjson qps "$qps" \
       '{mode: $mode, repeat: $rep, qps: $qps} + .' "$dir/base.json" > "$dir/run.json"
  done
  set_load 0
fi

if [[ $PART == *B* ]]; then
  set_load 0
  set_idle "$B_IDLE"
  p=0
  for cond in $PHASES; do
    p=$((p + 1))
    val=0; [ "$cond" = child ] && val=$B_CHILD
    sysctl -qw net.ipv4.tcp_child_ehash_entries="$val"
    echo "phase $p: $cond (tcp_child_ehash_entries=$val), recreating all pods"
    $K delete pods -n default --all --wait=false >/dev/null
    sleep 20; wait_ready; sleep 30
    for m in $(printf '%s\n' sockdiag5 sockdiag1 | shuf); do
      tag="${m}_${cond}_p${p}"
      if done_already "$OUT/B" "$tag"; then echo "[B] done already: $tag"; continue; fi
      dir="$OUT/B/$(date +%Y%m%d-%H%M%S)_$tag"
      echo "[B] $(basename "$dir")"
      measure "$m" "$dir"
      jq --arg mode "$m" --arg cond "$cond" --argjson phase "$p" --argjson child "$val" \
         '{mode: $mode, cond: $cond, phase: $phase, child_ehash: $child} + .' "$dir/base.json" > "$dir/run.json"
    done
  done
  sysctl -qw net.ipv4.tcp_child_ehash_entries=0
fi
echo "finished: $(date -u +%FT%TZ)" >> "$OUT/node.txt"
echo "Done."
