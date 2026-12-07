#!/bin/bash
# Run on the server node as root. Replaces Online Boutique with Sock Shop (the second application,
# Block X): Online Boutique is scaled to zero, Sock Shop is deployed into the default namespace with
# an `app` label on every pod (the label the collector and the injector use), and its Locust load
# test runs as deployment `loadgenerator` (excluded from the candidates, as for Online Boutique).
# Then the deployments are spread over the nodes with place.sh.
set -euo pipefail
K="k3s kubectl"
REF="${REF:-9dff06fae4981921caec6a62393a6ebfce4b3e3f}"  # microservices-demo/microservices-demo, master on 2023-12-05
USERS="${USERS:-10}"
BASE="https://raw.githubusercontent.com/microservices-demo/microservices-demo/$REF/deploy/kubernetes"

for d in $($K get deploy -n default -o name); do
  [ "$($K get "$d" -n default -o jsonpath='{.metadata.labels.demo}')" = sockshop ] || $K scale "$d" -n default --replicas=0 >/dev/null
done

curl -sfL "$BASE/complete-demo.yaml" \
  | awk 'BEGIN {RS = "\n---\n"; ORS = "\n---\n"} !/kind: Namespace/' \
  | sed -e '/namespace: sock-shop/d' -e 's/beta.kubernetes.io\/os/kubernetes.io\/os/' \
  | $K apply -n default -f - >/dev/null

cat <<EOF | $K apply -n default -f - >/dev/null
apiVersion: apps/v1
kind: Deployment
metadata:
  name: sockshop-loadgenerator
  labels: {demo: sockshop}
spec:
  replicas: 1
  selector: {matchLabels: {app: loadgenerator, demo: sockshop}}
  template:
    metadata: {labels: {app: loadgenerator, demo: sockshop}}
    spec:
      containers:
      - name: load-test
        image: weaveworksdemos/load-test:0.1.1
        command: ["/bin/sh"]
        args: ["-c", "while true; do locust --host http://front-end.default.svc.cluster.local -f /config/locustfile.py --clients $USERS --hatch-rate 5 --num-request 1000 --no-web; done"]
EOF

for d in $(curl -sfL "$BASE/complete-demo.yaml" | awk '/^kind: Deployment/ {dep=1} dep && /^  name:/ {print $2; dep=0}'); do
  $K label deploy "$d" -n default demo=sockshop --overwrite >/dev/null
  $K patch deploy "$d" -n default --type json \
    -p "[{\"op\":\"add\",\"path\":\"/spec/template/metadata/labels/app\",\"value\":\"$d\"}]" >/dev/null
done
# session-db runs the unpinned redis:alpine image on a read-only root filesystem. Current Redis then
# fails its RDB snapshots and refuses writes (MISCONF), sessions break, and front-end crashes on the
# orders path. Snapshots are not needed for a session cache, so they are turned off.
$K patch deploy session-db -n default --type json \
  -p '[{"op":"add","path":"/spec/template/spec/containers/0/args","value":["--save","","--appendonly","no"]}]' >/dev/null
$K rollout status deploy/session-db -n default --timeout=180s >/dev/null
# carts-db and orders-db use the unpinned `mongo` image. MongoDB 6+ removed the legacy OP_QUERY
# protocol that the 2017 Java services use, so every cart and order call fails. Pin them to 3.4.
for d in carts-db orders-db; do
  $K set image deploy/"$d" -n default "$d"=mongo:3.4 >/dev/null
done
for d in carts-db orders-db; do $K rollout status deploy/"$d" -n default --timeout=300s >/dev/null; done
mkdir -p /pilot/results-aws-x
echo "microservices-demo $REF, deployed $(date -u +%FT%TZ)" > /pilot/results-aws-x/sockshop-version.txt
$K get pods -n default -l 'app in (session-db,carts-db,orders-db,user-db,catalogue-db,rabbitmq)' \
  -o jsonpath='{range .items[*]}{.metadata.labels.app} {.status.containerStatuses[0].imageID}{"\n"}{end}' \
  >> /pilot/results-aws-x/sockshop-version.txt
VICTIMS="${VICTIMS:-catalogue carts user payment}" LOADGEN=sockshop-loadgenerator /pilot/scripts/aws/place.sh
