#!/bin/bash
# Run inside the VM as root. Deploys the latest Online Boutique release (or TAG, e.g. TAG=v0.10.7) with
# its Locust load generator.
set -euo pipefail
K="k3s kubectl"
USERS="${USERS:-30}"

TAG=${TAG:-$(curl -s https://api.github.com/repos/GoogleCloudPlatform/microservices-demo/releases/latest | jq -r .tag_name)}
echo "Online Boutique release: $TAG"
echo "$TAG" > /pilot/results/online-boutique-version.txt

$K apply -f "https://raw.githubusercontent.com/GoogleCloudPlatform/microservices-demo/${TAG}/release/kubernetes-manifests.yaml"
$K set env deployment/loadgenerator USERS="$USERS"

# On an arm64 Mac the images run under Rosetta, which needs more memory and CPU. With the upstream
# limits (128Mi, 300m) cartservice (.NET) is OOM-killed every few minutes and runs half-throttled
# at baseline. currencyservice (Node) grows about 2 MiB per run and hits 128Mi after about an hour;
# paymentservice (Node) and adservice (Java) also run close to their limits. Not needed on x86 nodes.
if [ "$(uname -m)" = "aarch64" ]; then
  $K set resources deployment/cartservice -c server --limits=cpu=600m,memory=512Mi --requests=cpu=200m,memory=128Mi
  $K set resources deployment/currencyservice -c server --limits=memory=512Mi
  $K set resources deployment/paymentservice -c server --limits=memory=512Mi
  $K set resources deployment/adservice -c server --limits=memory=600Mi
fi

echo "Waiting for all pods (first pull takes a few minutes)..."
$K wait --for=condition=Available deployment --all --timeout=900s
$K get pods -o wide
echo "If a pod shows 'exec format error', that image has no arm64 build; see README."
