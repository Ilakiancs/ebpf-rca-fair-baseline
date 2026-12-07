#!/bin/bash
# Cost experiment 2 (results-overhead2/PREREG.md): adds the netlink poller and the CO-RE collector,
# and a second pod count (the application plus IDLE idle pods). Run inside the VM as root, after
# `make -C /pilot/collector/core`.
#
#   REPEATS=5 DUR=90 IDLE=80 ./run_overhead2.sh      (~2.5 h)
# Scaling test (results-aws-scale/PREREG.md), on one large AWS node:
#   IDLE_LEVELS="0 100 200 400" REPEATS=3 DUR=60 OUT=/pilot/results-aws-scale ./run_overhead2.sh
set -euo pipefail
PILOT=${PILOT_DIR:-/pilot}
OUT=${OUT:-$PILOT/results-overhead2}
REPEATS=${REPEATS:-5}
DUR=${DUR:-90}
SETTLE=${SETTLE:-10}
IDLE=${IDLE:-80}
IDLE_LEVELS=${IDLE_LEVELS:-"0 $IDLE"}  # idle-pod counts, each run once per repeat in random order
MODES=${MODES:-"none counters ss5 ss1 sockdiag5 sockdiag1 ebpf ebpf_core"}
mkdir -p "$OUT"
for b in core_collector sockdiag; do
  [ -x "$PILOT/collector/core/build/$b" ] || { echo "build $b first: make -C $PILOT/collector/core"; exit 1; }
done

sysctl -qw kernel.bpf_stats_enabled=1
cleanup() { sysctl -qw kernel.bpf_stats_enabled=0; k3s kubectl delete deploy idle --ignore-not-found >/dev/null; }
trap cleanup EXIT
fe=$(k3s kubectl get svc frontend -n default -o jsonpath='{.spec.clusterIP}')
pause_ref=$(k3s crictl images | awk '/mirrored-pause/ && !f {print $1":"$2; f=1}')

set_idle() {  # scale the idle deployment to $1 pods and wait until they are all running
  k3s kubectl apply -f - >/dev/null <<YAML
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
  for _ in $(seq 1 600); do
    ready=$(k3s kubectl get deploy idle -o jsonpath='{.status.readyReplicas}')
    total=$(k3s kubectl get pods -l app=idle --no-headers 2>/dev/null | wc -l)
    if [ "${ready:-0}" -eq "$1" ] && [ "$total" -eq "$1" ]; then return 0; fi
    sleep 2
  done
  echo "idle pods did not reach $1"; exit 1
}

busy() {
  awk '/^cpu /{t=0; for(i=2;i<=NF;i++) t+=$i; idle=$5+$6; print t-idle, t}' /proc/stat
}

plan=()
for r in $(seq 1 "$REPEATS"); do
  for s in $(printf '%s\n' $IDLE_LEVELS | shuf); do
    for m in $(printf '%s\n' $MODES | shuf); do plan+=("$m $r $s"); done
  done
done
n=${#plan[@]}; i=0; cur=-1
for item in "${plan[@]}"; do
  set -- $item; mode=$1; rep=$2; idle=$3; i=$((i + 1))
  if [ "$idle" != "$cur" ]; then
    echo "scaling idle pods to $idle"; set_idle "$idle"; cur=$idle; sleep 30
  fi
  dir="$OUT/$(date +%Y%m%d-%H%M%S)_${mode}_i${idle}_r${rep}"
  if ls -d "$OUT"/*_"${mode}_i${idle}_r${rep}" >/dev/null 2>&1 && \
     [ -s "$(ls -d "$OUT"/*_"${mode}_i${idle}_r${rep}" | head -1)/run.json" ]; then
    echo "[$i/$n] done already: ${mode}_i${idle}_r${rep}"; continue
  fi
  mkdir -p "$dir"
  echo "[$i/$n] $(basename "$dir")"
  sleep "$SETTLE"
  ( end=$(( $(date +%s) + DUR )); while [ "$(date +%s)" -lt "$end" ]; do
      curl -o /dev/null -s -m 5 -w '%{time_total} %{http_code}\n' "http://$fe/" || echo "5 000"
      sleep 0.2
    done ) > "$dir/latency.txt" &
  probe=$!
  read -r b0 t0 < <(busy)
  python3 "$PILOT/collector/overhead_load.py" "$mode" "$DUR" > "$dir/cost.json"
  read -r b1 t1 < <(busy)
  wait "$probe" || true
  pods=$(k3s kubectl get pods -n default --no-headers | wc -l)
  jq -n --arg mode "$mode" --argjson rep "$rep" --argjson idle "$idle" --argjson pods "$pods" \
     --argjson busy "$(( b1 - b0 ))" --argjson total "$(( t1 - t0 ))" --slurpfile cost "$dir/cost.json" \
     '{mode: $mode, repeat: $rep, idle_pods: $idle, pods: $pods, node_busy_frac: ($busy / $total), cost: $cost[0]}' \
     > "$dir/run.json"
done
echo "Done: $n runs in $OUT"
