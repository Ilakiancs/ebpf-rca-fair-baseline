#!/bin/bash
# Run on the server node as root. Undoes deploy-sockshop.sh: Sock Shop is scaled to zero and every
# Online Boutique deployment back to one replica, then the deployments are spread with place.sh.
set -euo pipefail
K="k3s kubectl"
for d in $($K get deploy -n default -o name); do
  if [ "$($K get "$d" -n default -o jsonpath='{.metadata.labels.demo}')" = sockshop ]; then
    $K scale "$d" -n default --replicas=0 >/dev/null
  else
    $K scale "$d" -n default --replicas=1 >/dev/null
  fi
done
/pilot/scripts/aws/place.sh
