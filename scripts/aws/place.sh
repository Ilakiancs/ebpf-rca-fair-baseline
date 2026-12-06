#!/bin/bash
# Run on the server node as root. Pins each Online Boutique deployment to one node, so the victim
# services sit on different nodes and calls between them cross the network. Victims are spread first
# (round robin), then the other services continue the round robin; the load generator stays on the
# server node. Waits until every deployment is available again and prints the placement.
set -euo pipefail
K="k3s kubectl"
VICTIMS="${VICTIMS:-currencyservice productcatalogservice cartservice recommendationservice}"
mapfile -t nodes < <($K get nodes -o jsonpath='{range .items[*]}{.metadata.creationTimestamp} {.metadata.name}{"\n"}{end}' | sort | awk '{print $2}')
others=$($K get deploy -n default -o jsonpath='{.items[*].metadata.name}' | tr ' ' '\n' | grep -vxF -f <(echo "$VICTIMS" | tr ' ' '\n'; echo loadgenerator) | sort)
i=0
for d in $VICTIMS $others; do
  node=${nodes[$((i % ${#nodes[@]}))]}
  $K patch deploy "$d" -n default --type merge \
    -p "{\"spec\":{\"template\":{\"spec\":{\"nodeSelector\":{\"kubernetes.io/hostname\":\"$node\"}}}}}" >/dev/null
  i=$((i + 1))
done
$K patch deploy loadgenerator -n default --type merge \
  -p "{\"spec\":{\"template\":{\"spec\":{\"nodeSelector\":{\"kubernetes.io/hostname\":\"${nodes[0]}\"}}}}}" >/dev/null
for d in $($K get deploy -n default -o name); do $K rollout status "$d" -n default --timeout=600s >/dev/null; done
$K wait --for=condition=Available deploy --all -n default --timeout=600s >/dev/null
$K get pods -n default -o custom-columns=POD:.metadata.labels.app,NODE:.spec.nodeName --no-headers | sort
