#!/bin/bash
# Action study (results-aws-action/) on one c6i.2xlarge node. Run as root on the node, after
#   TYPE=c6i.2xlarge scripts/aws/cluster.sh up 1 && scripts/aws/cluster.sh setup
#
#   run_action.sh gates          deploy, calibrate the loads, one gate run per victim (about 1.5 h)
#   run_action.sh run [options]  the registered runs (about 9 h); start it again to resume
# Use tmux or nohup, so that a dropped SSH connection does not stop it. Then, on the workstation:
# scripts/aws/cluster.sh fetch && scripts/aws/cluster.sh down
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

case "${1:-}" in
  gates)
    [ ! -f "$OUT/PREREG.md" ] || { echo "already registered: the gates come before registration" >&2; exit 1; }
    prepare
    python3 "$PILOT/analysis/action.py" --selftest | tail -15
    {
      echo "date: $(date -u +%FT%TZ)"; echo "kernel: $(uname -r), $(nproc) CPUs"
      echo "k3s: $(k3s --version | head -1)"; lscpu -e=CPU,CORE
      sysctl kernel.sched_schedstats; cat /sys/kernel/debug/sched/base_slice_ns
    } > "$OUT/environment.txt"
    python3 "$PILOT/collector/core/validate_blame.py" 30 --json "$OUT/validate_blame.json" | tail -1
    python3 "$PILOT/scripts/run_action.py" calibrate --loads "$OUT/loads.json"
    # Gate runs are kept but never count, and they never compare the two pods.
    python3 "$PILOT/scripts/run_action.py" smoke --out "$SMOKE" --loads "$OUT/loads.json"
    python3 "$PILOT/analysis/action.py" --gates "$SMOKE" | tee "$OUT/gates.txt"
    ;;
  run)
    shift
    for f in PREREG.md loads.json; do  # cluster.sh does not copy results*, and the loads are registered: do not calibrate again
      [ -f "$OUT/$f" ] || { echo "copy results-aws-action/$f to $OUT/ first: nothing runs unregistered" >&2; exit 1; }
    done
    prepare
    python3 "$PILOT/scripts/run_action.py" run --out "$OUT" --loads "$OUT/loads.json" "$@"
    ;;
  *)
    sed -n '2,10p' "$0"; exit 1 ;;
esac
