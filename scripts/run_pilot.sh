#!/bin/bash
# Run inside the VM as root. Runs the pilot matrix in random order; one folder per run under /pilot/results.
#
# Each run: wait until healthy -> start collector -> BASELINE s normal -> FAULT s fault -> TAIL s -> stop.
# Defaults: 4 services x 4 neighbour levels x 3 repeats + 4 cpu control runs = 52 runs of about 4 min = about 3.5 h.
# The neighbour sweep answers the pilot question; the cpu fault is a control every arm should catch.
# Quick smoke test: SERVICES=currencyservice REPEATS=1 ./run_pilot.sh
#
# PILOT=net runs the network pilot instead: netem delay and loss on the victim pod,
# 4 services x 4 levels x 3 repeats = 48 runs, about 3.2 h, into /pilot/results-net.
# PILOT=burst runs the bursty-fault pilot (same size) into /pilot/results-burst.
# PILOT=confirm runs the pre-registered confirmation (2 levels x 4 services x 4 repeats = 32 runs).
#
# Resumable: a run is skipped if a valid run of the same fault, service, level and repeat is already
# in /pilot/results. If the run stops (sleep, crash) or some runs are flagged invalid, start it again.
set -euo pipefail
K="k3s kubectl"
PILOT="${PILOT:-cpu}"
if [ "$PILOT" = confirm ]; then  # see /pilot/results-confirm/PREREG.md
  CPU_LEVELS="${CPU_LEVELS:-}"; NEIGHBOR_LEVELS="${NEIGHBOR_LEVELS:-}"
  NET_LEVELS="${NET_LEVELS:-bdelay:100x0.5 bdelay:100x0.25}"
  REPEATS="${REPEATS:-4}"
  OUT="${OUT:-/pilot/results-confirm}"
  export PERIOD="${PERIOD:-7}" TOGGLE="${TOGGLE:-change}"  # 7 s: out of step with 10 s kubelet probes
fi
if [ "$PILOT" = burst ]; then  # see /pilot/results-burst/PREREG.md
  CPU_LEVELS="${CPU_LEVELS:-}"; NEIGHBOR_LEVELS="${NEIGHBOR_LEVELS:-}"
  NET_LEVELS="${NET_LEVELS:-bdelay:20x1 bdelay:100x1 bdelay:100x0.5 bloss:10x1}"
  OUT="${OUT:-/pilot/results-burst}"
fi
if [ "$PILOT" = net ]; then
  CPU_LEVELS="${CPU_LEVELS:-}"; NEIGHBOR_LEVELS="${NEIGHBOR_LEVELS:-}"
  NET_LEVELS="${NET_LEVELS:-delay:5 delay:50 loss:1 loss:5}"   # <fault>:<ms or %>
  OUT="${OUT:-/pilot/results-net}"
fi
NET_LEVELS="${NET_LEVELS:-}"
BASELINE="${BASELINE:-90}"
FAULT_SECS="${FAULT_SECS:-90}"
TAIL="${TAIL:-15}"
COOLDOWN="${COOLDOWN:-30}"
REPEATS="${REPEATS:-3}"          # per neighbour level
CPU_REPEATS="${CPU_REPEATS:-1}"  # per cpu level
SERVICES="${SERVICES:-currencyservice productcatalogservice cartservice recommendationservice}"
CPU_LEVELS="${CPU_LEVELS-40}"   # stress-ng --cpu-load percent, 2 workers inside the container
# Noisy neighbour on the victim's CPU, as <workers>x<load %>: from a quarter of one CPU up to three
# full workers. The mild end is where the arms are expected to differ.
NEIGHBOR_LEVELS="${NEIGHBOR_LEVELS-1x25 1x50 1x100 3x100}"
OUT="${OUT:-/pilot/results}"; mkdir -p "$OUT"

# "<deployment> <total container restarts>" per pod, sorted; compared before and after each run.
restarts() {
  $K get pods -n default -o json \
    | jq -r '.items[] | "\(.metadata.labels.app) \([.status.containerStatuses[]?.restartCount] | add)"' | sort
}

# Undo any CPU pinning left behind by an interrupted neighbour fault.
reset_affinity() {
  local all="0-$(( $(nproc) - 1 ))"
  for p in $(cat $(find /sys/fs/cgroup/kubepods* -name cgroup.procs) 2>/dev/null); do
    taskset -a -p -c "$all" "$p" >/dev/null 2>&1 || true
  done
}

done_already() {  # fault svc level rep -> true if a valid run exists
  local f
  for f in "$OUT"/*_"$1"_"$2"_"$3"_r"$4"/label.json; do
    [ -f "$f" ] && grep -q '"valid": true' "$f" && return 0
  done
  return 1
}

plan=$(mktemp)
for r in $(seq "$REPEATS"); do
  for s in $SERVICES; do
    if [ "$r" -le "$CPU_REPEATS" ]; then for l in $CPU_LEVELS; do echo "cpu $s $l $r"; done; fi
    for l in $NEIGHBOR_LEVELS; do echo "neighbor $s $l $r"; done
    for fl in $NET_LEVELS; do echo "${fl%%:*} $s ${fl#*:} $r"; done
  done
done | shuf > "$plan"
total=$(wc -l < "$plan"); n=0; ran=0; invalid=0

while read -r fault svc level rep; do
  n=$((n + 1))
  if done_already "$fault" "$svc" "$level" "$rep"; then
    echo "[$n/$total] skip ${fault}_${svc}_${level}_r${rep}: already done"; continue
  fi
  id="$(date +%Y%m%d-%H%M%S)_${fault}_${svc}_${level}_r${rep}"
  dir="$OUT/$id"; mkdir -p "$dir"
  echo "[$n/$total] $id"

  reset_affinity
  if ! $K wait --for=condition=Ready pod --all -n default --timeout=300s >/dev/null; then
    echo "  pods not Ready after 300 s:"; $K get pods -n default | grep -v " 1/1 " || true
  fi
  $K get pods -n default -o json > "$dir/pods.json"
  restarts_before=$(restarts)

  python3 /pilot/collector/collector.py --out "$dir/metrics.csv" 2> "$dir/collector.log" &
  cpid=$!
  sleep "$BASELINE"

  valid=true; reason=""
  inject_time=$(date +%s.%N)
  if ! /pilot/faults/inject.sh "$fault" "$svc" "$level" "$FAULT_SECS" > "$dir/inject.log" 2>&1; then
    valid=false; reason="inject failed"; echo "  inject failed, see $dir/inject.log"
  fi
  end_time=$(date +%s.%N)

  sleep "$TAIL"
  kill "$cpid" 2>/dev/null || true; wait "$cpid" 2>/dev/null || true

  # A container restart during the run (OOM kill, failed probe) swamps the fault signal: flag the run.
  restarts_after=$(restarts)
  if [ "$restarts_after" != "$restarts_before" ]; then
    valid=false; reason="${reason:+$reason; }container restarted during run"
    echo "  container restarted during run:"; diff <(echo "$restarts_before") <(echo "$restarts_after") | grep '^>' || true
  fi
  [ "$valid" = true ] || invalid=$((invalid + 1))
  ran=$((ran + 1))

  cat > "$dir/label.json" <<EOF
{"fault": "$fault", "service": "$svc", "level": "$level", "repeat": $rep,
 "inject_time": $inject_time, "end_time": $end_time, "baseline_s": $BASELINE,
 "valid": $valid, "invalid_reason": "$reason"}
EOF
  sleep "$COOLDOWN"
done < "$plan"
rm -f "$plan"
echo "Done: ran $ran of $total runs ($invalid flagged invalid) in $OUT."
[ "$invalid" -eq 0 ] || echo "Start the script again to redo the invalid runs."
echo "Analyse with: python3 /pilot/analysis/analyze.py $OUT"
