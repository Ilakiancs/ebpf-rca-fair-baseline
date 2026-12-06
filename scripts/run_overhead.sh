#!/bin/bash
# Overhead experiment: what does each telemetry source cost? Run inside the VM as root.
#
# No fault is injected. The load generator keeps running at 30 users. Each run switches on ONE
# source (collector/overhead_load.py <mode>) for DUR seconds and records:
#   - CPU seconds used by that source (user + sys), and for eBPF the in-kernel BPF run time
#   - whole-node CPU busy fraction (/proc/stat)
#   - frontend request latency, probed with curl every 0.2 s from the node
# Modes are run in randomised blocks (every block has each mode once), so drift affects all equally.
#
#   REPEATS=6 DUR=120 ./run_overhead.sh       (~70 min)
set -euo pipefail
PILOT=${PILOT_DIR:-/pilot}
OUT=${OUT:-$PILOT/results-overhead}
REPEATS=${REPEATS:-6}
DUR=${DUR:-120}
SETTLE=${SETTLE:-15}
MODES=${MODES:-"none counters ss5 ss1 ebpf"}
mkdir -p "$OUT"

sysctl -qw kernel.bpf_stats_enabled=1   # needed for BPF run_time_ns; left on for every mode
trap 'sysctl -qw kernel.bpf_stats_enabled=0' EXIT
fe=$(k3s kubectl get svc frontend -n default -o jsonpath='{.spec.clusterIP}')

busy() {  # prints "busy total" jiffies from the aggregate cpu line
  awk '/^cpu /{t=0; for(i=2;i<=NF;i++) t+=$i; idle=$5+$6; print t-idle, t}' /proc/stat
}

plan=()
for r in $(seq 1 "$REPEATS"); do
  for m in $(printf '%s\n' $MODES | shuf); do plan+=("$m $r"); done
done
n=${#plan[@]}; i=0
for item in "${plan[@]}"; do
  set -- $item; mode=$1; rep=$2; i=$((i + 1))
  dir="$OUT/$(date +%Y%m%d-%H%M%S)_${mode}_r${rep}"
  mkdir -p "$dir"
  echo "[$i/$n] $(basename "$dir")"
  sleep "$SETTLE"

  # Latency probe for the whole run.
  ( end=$(( $(date +%s) + DUR )); while [ "$(date +%s)" -lt "$end" ]; do
      curl -o /dev/null -s -m 5 -w '%{time_total} %{http_code}\n' "http://$fe/" || echo "5 000"
      sleep 0.2
    done ) > "$dir/latency.txt" &
  probe=$!

  read -r b0 t0 < <(busy)
  python3 "$PILOT/collector/overhead_load.py" "$mode" "$DUR" > "$dir/cost.json"
  read -r b1 t1 < <(busy)
  wait "$probe" || true

  jq -n --arg mode "$mode" --argjson rep "$rep" --argjson busy "$(( b1 - b0 ))" --argjson total "$(( t1 - t0 ))" \
     --slurpfile cost "$dir/cost.json" \
     '{mode: $mode, repeat: $rep, node_busy_frac: ($busy / $total), cost: $cost[0]}' > "$dir/run.json"
done
echo "Done: $n runs in $OUT"
