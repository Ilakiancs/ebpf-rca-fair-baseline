#!/bin/bash
# Run on the server node of the AWS cluster as root (after cluster.sh setup and place.sh).
# Multi-node version of run_pilot.sh: one folder per run under $OUT, same label.json fields plus
# the victim's node, and the same metrics.csv format (rows from every node merged).
#
# Each run: wait until healthy -> start collector2.py on every node (1 s ticks) -> BASELINE s normal
# -> fault injected on the node that hosts the victim -> TAIL s -> collect and merge the CSVs.
#
# Blocks (see /pilot/results-aws/PREREG.md; P and Q have their own):
#   BLOCK=R  replication on real multi-node x86: the paper's key fault levels, 4 services x 3 repeats
#   BLOCK=N  the same faults under non-stationary load (load generator replicas change at random
#            times), 4 services x 2 repeats
#   BLOCK=F  new faults (memory pressure, I/O saturation, noisy neighbour pod), 4 services x 4 repeats
#   BLOCK=X  second application (Sock Shop, deploy-sockshop.sh first): 4 faults, 4 services x 3 repeats
#   BLOCK=P  sub-second socket polling against eBPF on delay bursts (results-aws-fast/PREREG.md):
#            per-namespace TCP hash tables (prep_fast.sh first), sock_diag polled every 100 ms,
#            2 burst levels, 4 services x 4 repeats
#   BLOCK=Q  active-only socket polling against eBPF (results-aws-active/PREREG.md): as P, with the
#            poller's active-only arms, 2 burst levels, 8 services x 5 repeats
# Smoke test: BLOCK=R SERVICES=currencyservice REPEATS=1 LEVELS="neighbor:3x100" OUT=/pilot/results-smoke
#
# Resumable as run_pilot.sh: a run is skipped if a valid run of the same fault, service, level and
# repeat is already in $OUT. The plan order is a seeded shuffle (SEED), so a restart keeps it.
set -euo pipefail
K="k3s kubectl"
BLOCK="${BLOCK:-R}"
case "$BLOCK" in
  R) LEVELS="${LEVELS:-neighbor:1x50 neighbor:3x100 delay:50 loss:5 bdelay:100x0.5 bdelay:100x0.25}"
     REPEATS="${REPEATS:-3}"; OUT="${OUT:-/pilot/results-aws}"; SHAPE="${SHAPE:-0}" ;;
  N) LEVELS="${LEVELS:-neighbor:1x50 neighbor:3x100 delay:50 loss:5 bdelay:100x0.5 bdelay:100x0.25}"
     REPEATS="${REPEATS:-2}"; OUT="${OUT:-/pilot/results-aws-ns}"; SHAPE="${SHAPE:-1}" ;;
  F) LEVELS="${LEVELS:-mem:16 io:5 culprit:2}"
     REPEATS="${REPEATS:-4}"; OUT="${OUT:-/pilot/results-aws-new}"; SHAPE="${SHAPE:-0}" ;;
  P) LEVELS="${LEVELS:-bdelay:100x0.5 bdelay:100x0.25}"
     REPEATS="${REPEATS:-4}"; OUT="${OUT:-/pilot/results-aws-fast}"; SHAPE="${SHAPE:-0}" ;;
  Q) LEVELS="${LEVELS:-bdelay:100x0.5 bdelay:100x0.25}"
     SERVICES="${SERVICES:-currencyservice productcatalogservice cartservice recommendationservice adservice checkoutservice shippingservice paymentservice}"
     REPEATS="${REPEATS:-5}"; OUT="${OUT:-/pilot/results-aws-active}"; SHAPE="${SHAPE:-0}" ;;
  X) LEVELS="${LEVELS:-neighbor:3x100 delay:50 loss:5 bdelay:100x0.5}"
     SERVICES="${SERVICES:-catalogue carts user payment}"
     REPEATS="${REPEATS:-3}"; OUT="${OUT:-/pilot/results-aws-x}"; SHAPE="${SHAPE:-0}" ;;
  *) echo "unknown BLOCK $BLOCK" >&2; exit 1 ;;
esac
SERVICES="${SERVICES:-currencyservice productcatalogservice cartservice recommendationservice}"
BASELINE="${BASELINE:-90}"
FAULT_SECS="${FAULT_SECS:-90}"
TAIL="${TAIL:-15}"
COOLDOWN="${COOLDOWN:-30}"
SEED="${SEED:-$BLOCK}"
FAULT_ENV="PERIOD=${PERIOD:-7} TOGGLE=${TOGGLE:-change}"  # bursts: 7 s period, as in the confirmation
SSH="ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10"
mkdir -p "$OUT"

mapfile -t NODE_IPS < <($K get nodes -o jsonpath='{range .items[*]}{.status.addresses[?(@.type=="InternalIP")].address}{"\n"}{end}')
node_ip() { $K get node "$1" -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}'; }

FAST_POLL=""; CHILD_EHASH=0
if [ "$BLOCK" = P ] || [ "$BLOCK" = Q ]; then
  FAST_POLL=0.1
  for ip in "${NODE_IPS[@]}"; do  # prep_fast.sh sets the tables and recreates the pods
    v=$($SSH "root@$ip" sysctl -n net.ipv4.tcp_child_ehash_entries)
    [ "$v" -gt 0 ] || { echo "node $ip: tcp_child_ehash_entries=$v; run prep_fast.sh first" >&2; exit 1; }
    CHILD_EHASH=$v
  done
fi

# Restart count and node of every application pod. The load generator is left out: Block N scales it
# on purpose, and its pods coming and going are not a fault in the application.
restarts() {
  $K get pods -n default -l 'app!=noisy,app!=loadgenerator' -o json \
    | jq -r '.items[] | "\(.metadata.labels.app) \(.spec.nodeName) \([.status.containerStatuses[]?.restartCount] | add)"' \
    | sort
}

# Undo CPU pinning and remove a culprit pod left behind by an interrupted run, on every node.
reset_nodes() {
  $K delete pod noisy -n default --ignore-not-found --wait=true >/dev/null 2>&1 || true
  for ip in "${NODE_IPS[@]}"; do
    $SSH "root@$ip" 'all="0-$(( $(nproc) - 1 ))"
      for p in $(cat $(find /sys/fs/cgroup/kubepods* -name cgroup.procs) 2>/dev/null); do
        taskset -a -p -c "$all" "$p" >/dev/null 2>&1 || true
      done' || true
  done
}

done_already() {  # fault svc level rep -> true if a valid run exists
  local f
  for f in "$OUT"/*_"$1"_"$2"_"$3"_r"$4"/label.json; do
    [ -f "$f" ] && grep -q '"valid": true' "$f" && return 0
  done
  return 1
}

# Non-stationary load: the load generator runs 1 to 3 replicas (30 users each), changed at random
# every 60 to 180 s for the whole block. Every change is logged with its time.
shaper_pid=""
if [ "$SHAPE" = 1 ]; then
  (
    RANDOM=$(( $(date +%s) % 32768 ))
    while true; do
      r=$(( RANDOM % 3 + 1 ))
      $K scale deploy/loadgenerator -n default --replicas="$r" >/dev/null
      echo "$(date +%s.%N) $r" >> "$OUT/load.log"
      sleep $(( 60 + RANDOM % 121 ))
    done
  ) &
  shaper_pid=$!
fi
cleanup() {
  [ -n "$shaper_pid" ] && kill "$shaper_pid" 2>/dev/null
  [ "$SHAPE" = 1 ] && $K scale deploy/loadgenerator -n default --replicas=1 >/dev/null 2>&1
  return 0
}
trap cleanup EXIT

plan=$(mktemp)
for r in $(seq "$REPEATS"); do
  for s in $SERVICES; do
    for fl in $LEVELS; do echo "${fl%%:*} $s ${fl#*:} $r"; done
  done
done | shuf --random-source=<(openssl enc -aes-256-ctr -pass pass:"$SEED" -nosalt -pbkdf2 </dev/zero 2>/dev/null) > "$plan"
total=$(wc -l < "$plan"); n=0; ran=0; invalid=0
dur=$((BASELINE + FAULT_SECS + TAIL + 10))

while read -r fault svc level rep <&3; do
  n=$((n + 1))
  if done_already "$fault" "$svc" "$level" "$rep"; then
    echo "[$n/$total] skip ${fault}_${svc}_${level}_r${rep}: already done"; continue
  fi
  id="$(date +%Y%m%d-%H%M%S)_${fault}_${svc}_${level}_r${rep}"
  dir="$OUT/$id"; mkdir -p "$dir"
  echo "[$n/$total] $id"

  reset_nodes
  if ! $K wait --for=condition=Ready pod --all -n default --timeout=300s >/dev/null; then
    echo "  pods not Ready after 300 s:"; $K get pods -n default | grep -v " 1/1 " || true
  fi
  $K get pods -n default -o json > "$dir/pods.json"
  restarts_before=$(restarts)
  vnode=$($K get pod -n default -l app="$svc" -o jsonpath='{.items[0].spec.nodeName}')
  vip=$(node_ip "$vnode")

  # One collector per node; each stops by itself after $dur s, so nothing is left running if this
  # script dies. Wait until every node has written its first row before the baseline starts.
  pids=()
  for ip in "${NODE_IPS[@]}"; do
    fast_args=""
    [ -n "$FAST_POLL" ] && fast_args="--fast-poll $FAST_POLL --cost-out /tmp/run_$id.cost.json"
    $SSH "root@$ip" "python3 /pilot/collector/collector2.py --out /tmp/run_$id.csv --duration $dur $fast_args" \
      2> "$dir/collector_$ip.log" &
    pids+=($!)
  done
  for ip in "${NODE_IPS[@]}"; do
    for _ in $(seq 60); do
      [ "$($SSH "root@$ip" "cat /tmp/run_$id.csv 2>/dev/null | wc -l")" -gt 1 ] && break
      sleep 1
    done
  done
  start_time=$(date +%s.%N)
  sleep "$BASELINE"

  valid=true; reason=""
  inject_time=$(date +%s.%N)
  if ! $SSH "root@$vip" "$FAULT_ENV /pilot/faults/inject.sh $fault $svc $level $FAULT_SECS" > "$dir/inject.log" 2>&1; then
    valid=false; reason="inject failed"; echo "  inject failed, see $dir/inject.log"
  fi
  end_time=$(date +%s.%N)
  sleep "$TAIL"

  for p in "${pids[@]}"; do wait "$p" || true; done
  first=1
  for ip in "${NODE_IPS[@]}"; do
    if [ "$first" = 1 ]; then
      $SSH "root@$ip" "cat /tmp/run_$id.csv" > "$dir/metrics.csv"; first=0
    else
      $SSH "root@$ip" "tail -n +2 /tmp/run_$id.csv" >> "$dir/metrics.csv"
    fi
    if [ -n "$FAST_POLL" ]; then
      $SSH "root@$ip" "cat /tmp/run_$id.cost.json" > "$dir/poller_$ip.json" || true
    fi
    $SSH "root@$ip" "rm -f /tmp/run_$id.csv /tmp/run_$id.cost.json"
  done

  restarts_after=$(restarts)
  if [ "$restarts_after" != "$restarts_before" ]; then
    valid=false; reason="${reason:+$reason; }container restarted or moved during run"
    echo "  container restarted or moved during run:"; diff <(echo "$restarts_before") <(echo "$restarts_after") | grep '^>' || true
  fi
  [ "$valid" = true ] || invalid=$((invalid + 1))
  ran=$((ran + 1))
  if [ "$SHAPE" = 1 ]; then  # load changes in force during the run: the last one before it, and any inside
    awk -v s="$start_time" -v e="$end_time" '
      $1 < s {last = $0}
      $1 >= s && $1 <= e {if (last != "") {print last; last = ""}; print; inside = 1}
      END {if (!inside && last != "") print last}' "$OUT/load.log" > "$dir/load.log"
  fi

  cat > "$dir/label.json" <<EOF
{"fault": "$fault", "service": "$svc", "level": "$level", "repeat": $rep,
 "inject_time": $inject_time, "end_time": $end_time, "baseline_s": $BASELINE,
 "valid": $valid, "invalid_reason": "$reason",
 "block": "$BLOCK", "node": "$vnode", "nodes": ${#NODE_IPS[@]}, "tick_s": 1, "shaped_load": $([ "$SHAPE" = 1 ] && echo true || echo false),
 "culprit": $([ "$fault" = culprit ] && echo '"noisy"' || echo null),
 "fast_poll_s": ${FAST_POLL:-null}, "child_ehash": $CHILD_EHASH}
EOF
  sleep "$COOLDOWN"
done 3< "$plan"
rm -f "$plan"
echo "Done: ran $ran of $total runs ($invalid flagged invalid) in $OUT."
[ "$invalid" -eq 0 ] || echo "Start the script again to redo the invalid runs."
