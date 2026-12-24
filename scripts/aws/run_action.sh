#!/bin/bash
# Action study (results-aws-action/) on one c6i.2xlarge node. Run as root on the node, after
#   TYPE=c6i.2xlarge scripts/aws/cluster.sh up 1 && scripts/aws/cluster.sh setup
#
#   run_action.sh gates          deploy, calibrate the loads, one gate run per victim (about 1.5 h)
#   run_action.sh run 1|2|3|4    one part of the registered runs (22 runs, about 3.5 h), each on its own fresh node; start it again to resume
# Use tmux or nohup, so that a dropped SSH connection does not stop it. On the workstation, all the time:
#   scripts/aws/cluster.sh mirror    copies the results back every 5 minutes, so that a lost node costs one run at most
# and at the end scripts/aws/cluster.sh fetch && scripts/aws/cluster.sh down.
# If a node is lost: start a new one, scripts/aws/cluster.sh push (brings the records along), then the same part again:
# it starts from its first run, because all runs of a part must come from one machine. The runs of the lost node are kept, but do not count.
set -euo pipefail
PILOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT=${OUT:-$PILOT/results-aws-action}
SMOKE=$PILOT/results-smoke/action
K="k3s kubectl"
mkdir -p "$OUT" "$PILOT/results"  # deploy-app.sh notes the application's version in results/

prepare() {
  make -s -C "$PILOT/collector/core" culprit
  $K get deploy frontend >/dev/null 2>&1 || TAG=v0.10.7 USERS=30 "$PILOT/scripts/deploy-app.sh"
  $K wait --for=condition=Available deployment --all -n default --timeout=600s >/dev/null
  python3 "$PILOT/scripts/run_action.py" setup
}

describe() {
  echo "date: $(date -u +%FT%TZ)"; echo "kernel: $(uname -r), $(nproc) CPUs"
  echo "k3s: $(k3s --version | head -1)"; lscpu -e=CPU,CORE
  sysctl kernel.sched_schedstats; cat /sys/kernel/debug/sched/base_slice_ns
}

case "${1:-}" in
  gates)
    [ ! -f "$OUT/PREREG.md" ] || { echo "already registered: the gates come before registration" >&2; exit 1; }
    prepare
    python3 "$PILOT/analysis/action.py" --selftest | tail -15
    describe > "$OUT/environment.txt"
    python3 "$PILOT/collector/core/validate_blame.py" 30 --json "$OUT/validate_blame.json" | tail -1
    python3 "$PILOT/scripts/run_action.py" calibrate --loads "$OUT/loads.json"
    # Gate runs are kept but never count, and they never compare the two pods.
    python3 "$PILOT/scripts/run_action.py" smoke --out "$SMOKE" --loads "$OUT/loads.json"
    python3 "$PILOT/analysis/action.py" --gates "$SMOKE" | tee "$OUT/gates.txt"
    ;;
  run)
    N=${2:-}
    [[ "$N" == [1234] ]] || { echo "which part of the study? run_action.sh run 1 to 4, each on its own fresh node" >&2; exit 1; }
    shift 2
    for f in PREREG.md AMENDMENT-1.md loads.json; do  # cluster.sh does not copy results*, and the loads are registered: do not calibrate again
      [ -f "$OUT/$f" ] || { echo "$OUT/$f is missing: scripts/aws/cluster.sh push brings it. Nothing runs unregistered" >&2; exit 1; }
    done
    grep -q '^\*\*Status: in force' "$OUT/AMENDMENT-1.md" || { echo "AMENDMENT-1.md is not in force yet" >&2; exit 1; }
    prepare
    describe > "$OUT/environment-$N-$(date -u +%Y%m%d-%H%M%S).txt"  # one per start: never overwrite what a lost node wrote
    python3 "$PILOT/scripts/run_action.py" run --deployment "$N" --out "$OUT" --loads "$OUT/loads.json" "$@"
    ;;
  *)
    sed -n '2,10p' "$0"; exit 1 ;;
esac
