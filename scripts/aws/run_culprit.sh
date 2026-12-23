#!/bin/bash
# Culprit attribution pilot (results-aws-culprit/) on one c6i.2xlarge node. Run as root on the node, after
#   TYPE=c6i.2xlarge scripts/aws/cluster.sh up 1 && scripts/aws/cluster.sh setup
#
#   run_culprit.sh gates          deploy, check the blame probe against perf, short smoke runs
#   run_culprit.sh run [options]  the registered runs (about 4 h); start it again to resume
# Use tmux or nohup for `run`, so that a dropped SSH connection does not stop it. Then, on the
# workstation: scripts/aws/cluster.sh fetch && scripts/aws/cluster.sh down
set -euo pipefail
PILOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT=${OUT:-$PILOT/results-aws-culprit}
K="k3s kubectl"
mkdir -p "$OUT" "$PILOT/results"  # deploy-app.sh notes the application's version in results/

prepare() {
  make -s -C "$PILOT/collector/core" culprit
  $K get deploy frontend >/dev/null 2>&1 || TAG=v0.10.7 USERS=30 "$PILOT/scripts/deploy-app.sh"
  $K wait --for=condition=Available deployment --all -n default --timeout=600s >/dev/null
  python3 "$PILOT/scripts/run_culprit.py" setup
}

case "${1:-}" in
  gates)
    prepare
    {
      echo "date: $(date -u +%FT%TZ)"; echo "kernel: $(uname -r), $(nproc) CPUs"
      echo "k3s: $(k3s --version | head -1)"; lscpu -e=CPU,CORE
      sysctl kernel.sched_schedstats; cat /sys/kernel/debug/sched/base_slice_ns
    } > "$OUT/environment.txt"
    for i in 1 2 3; do
      python3 "$PILOT/collector/core/validate_blame.py" 30 --json "$OUT/validate_blame_$i.json" | tail -1
    done
    # Smoke runs are looked at and thrown away: they are not part of the pilot.
    python3 "$PILOT/scripts/run_culprit.py" run --out "$PILOT/results-smoke/culprit" --repeats 1 \
      --baseline 15 --contention 25 --freeze 30 --between 5 --cooldown 2 --seed 1
    python3 "$PILOT/analysis/culprit.py" "$PILOT/results-smoke/culprit" --detail
    ;;
  run)
    shift
    [ -f "$OUT/PREREG.md" ] || { echo "copy results-aws-culprit/PREREG.md here first: nothing runs unregistered" >&2; exit 1; }
    prepare
    python3 "$PILOT/scripts/run_culprit.py" run --out "$OUT" "$@"
    ;;
  *)
    sed -n '2,10p' "$0"; exit 1 ;;
esac
