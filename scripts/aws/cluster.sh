#!/bin/bash
# Manages the multi-node testbed on AWS from the workstation. Needs the AWS CLI (profile and region
# from AWS_PROFILE / AWS_REGION), an EC2 key pair named $KEY with its private key at ~/.ssh/$KEY.pem,
# and a security group named $KEY that allows SSH from this machine and all traffic between members.
#
#   cluster.sh up <n>      launch n more nodes (TYPE, default c6i.xlarge, Ubuntu 24.04 x86_64)
#                          (setup: K3S_SERVER_ARGS adds flags to the k3s server)
#   cluster.sh setup       copy the code, install tools, form the k3s cluster (first node = server)
#   cluster.sh sync        copy the code again (results are never overwritten)
#   cluster.sh fetch       copy the results-aws* folders from the server node back to this machine
#   cluster.sh mirror      fetch every 5 minutes until stopped
#   cluster.sh push        copy results-aws-action to the server node: the rules, the loads and, after a lost node, the finished runs
#   cluster.sh ssh [i]     shell on node i (default 1)
#   cluster.sh down        terminate every instance tagged project=$KEY
set -euo pipefail
KEY=${KEY:-ebpf-research}
TYPE=${TYPE:-c6i.xlarge}
K3S_VERSION=${K3S_VERSION:-v1.37.3+k3s1}
# Extra k3s server flags. The scaling test (results-aws-scale) needs room for 500 pods on one node:
#   K3S_SERVER_ARGS="--kubelet-arg=max-pods=500 --kube-controller-manager-arg=node-cidr-mask-size=22"
K3S_SERVER_ARGS=${K3S_SERVER_ARGS:-}
PILOT="$(cd "$(dirname "$0")/../.." && pwd)"
SSH="ssh -i $HOME/.ssh/$KEY.pem -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=$HOME/.ssh/known_hosts_$KEY -o ConnectTimeout=20"

nodes() {  # "public-ip private-ip name" per running node, in launch order
  aws ec2 describe-instances --filters "Name=tag:project,Values=$KEY" "Name=instance-state-name,Values=running" \
    --query 'sort_by(Reservations[].Instances[], &LaunchTime)[].[PublicIpAddress,PrivateIpAddress,Tags[?Key==`Name`]|[0].Value]' \
    --output text
}
pub() { nodes | sed -n "${1}p" | awk '{print $1}'; }
priv() { nodes | sed -n "${1}p" | awk '{print $2}'; }
count() { nodes | wc -l | tr -d ' '; }
sync_code() {
  rsync -a --delete -e "$SSH" --rsync-path="sudo rsync" --exclude 'results*' --exclude 'paper' --exclude '.git' \
    --exclude 'collector/core/build' --exclude '__pycache__' --exclude 'lima' --exclude '/*.log' "$PILOT/" "ubuntu@$1:/pilot/"
}

case "${1:-}" in
  up)
    n=${2:?number of nodes}
    sg=$(aws ec2 describe-security-groups --filters Name=group-name,Values="$KEY" --query 'SecurityGroups[0].GroupId' --output text)
    ami=$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
      --query Parameter.Value --output text)
    first=$(nodes | head -1 | awk '{print $2}')
    subnet_args=()
    if [ -n "$first" ]; then  # same subnet (and so the same availability zone) as the existing nodes
      subnet=$(aws ec2 describe-instances --filters "Name=private-ip-address,Values=$first" \
        --query 'Reservations[0].Instances[0].SubnetId' --output text)
      subnet_args=(--subnet-id "$subnet")
    fi
    start=$(( $(count) + 1 ))
    for i in $(seq "$start" $((start + n - 1))); do
      aws ec2 run-instances --image-id "$ami" --instance-type "$TYPE" --key-name "$KEY" --security-group-ids "$sg" \
        ${subnet_args[@]+"${subnet_args[@]}"} --metadata-options HttpTokens=required \
        --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=40,VolumeType=gp3,DeleteOnTermination=true}' \
        --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=ebpf-node$i},{Key=project,Value=$KEY}]" \
        --query 'Instances[0].InstanceId' --output text
    done
    ;;
  setup)
    n=$(count); server=$(priv 1)
    for i in $(seq 1 "$n"); do
      ip=$(pub "$i")
      until $SSH "ubuntu@$ip" true 2>/dev/null; do sleep 5; done
      sync_code "$ip"
      $SSH "ubuntu@$ip" "sudo mkdir -p /pilot/results && sudo /pilot/scripts/aws/setup-node.sh" | tail -1 &
    done
    wait
    s=$(pub 1)
    $SSH "ubuntu@$s" "command -v k3s >/dev/null || curl -sfL https://get.k3s.io | sudo INSTALL_K3S_VERSION='$K3S_VERSION' \
      INSTALL_K3S_EXEC='server --write-kubeconfig-mode 644 $K3S_SERVER_ARGS' sh - >/dev/null"
    token=$($SSH "ubuntu@$s" sudo cat /var/lib/rancher/k3s/server/node-token)
    # The server's root key lets the experiment runner reach every node.
    $SSH "ubuntu@$s" 'sudo test -f /root/.ssh/id_ed25519 || sudo ssh-keygen -q -t ed25519 -N "" -f /root/.ssh/id_ed25519'
    rootpub=$($SSH "ubuntu@$s" sudo cat /root/.ssh/id_ed25519.pub)
    kubeconfig=$($SSH "ubuntu@$s" sudo cat /etc/rancher/k3s/k3s.yaml | sed "s/127.0.0.1/$server/")
    for i in $(seq 1 "$n"); do
      ip=$(pub "$i")
      $SSH "ubuntu@$ip" "sudo mkdir -p /root/.ssh && grep -qF '$rootpub' /root/.ssh/authorized_keys 2>/dev/null || echo '$rootpub' | sudo tee -a /root/.ssh/authorized_keys >/dev/null"
      [ "$i" -eq 1 ] && continue
      $SSH "ubuntu@$ip" "command -v k3s >/dev/null || curl -sfL https://get.k3s.io | sudo INSTALL_K3S_VERSION='$K3S_VERSION' \
        K3S_URL='https://$server:6443' K3S_TOKEN='$token' sh - >/dev/null"
      echo "$kubeconfig" | $SSH "ubuntu@$ip" "sudo mkdir -p /etc/rancher/k3s && sudo tee /etc/rancher/k3s/k3s.yaml >/dev/null"
      $SSH "ubuntu@$s" "sudo ssh -o StrictHostKeyChecking=accept-new root@$(priv "$i") true"
    done
    $SSH "ubuntu@$s" "sudo k3s kubectl get nodes -o wide"
    ;;
  sync)
    for i in $(seq 1 "$(count)"); do sync_code "$(pub "$i")"; done
    ;;
  fetch)
    # Only the folders the AWS runner writes, so the local results of the VM experiments are untouched.
    # -u: a newer file here, such as the study's rules, is never replaced by an older copy.
    rsync -au -e "$SSH" --rsync-path="sudo rsync" --include 'results-aws*/***' --include 'results-smoke/***' \
      --exclude '*' "ubuntu@$(pub 1):/pilot/" "$PILOT/"
    echo "copied results-aws* and results-smoke to $PILOT/"
    ;;
  mirror)
    while true; do "$0" fetch || echo "fetch failed, trying again in 5 minutes" >&2; sleep 300; done
    ;;
  push)  # adds and updates, never deletes
    rsync -au -e "$SSH" --rsync-path="sudo rsync" --exclude NOVELTY.md "$PILOT/results-aws-action" "ubuntu@$(pub 1):/pilot/"
    ;;
  ssh)
    exec $SSH "ubuntu@$(pub "${2:-1}")"
    ;;
  down)
    ids=$(aws ec2 describe-instances --filters "Name=tag:project,Values=$KEY" \
      "Name=instance-state-name,Values=pending,running,stopping,stopped" --query 'Reservations[].Instances[].InstanceId' --output text)
    [ -n "$ids" ] && aws ec2 terminate-instances --instance-ids $ids --query 'TerminatingInstances[].InstanceId' --output text
    ;;
  *)
    sed -n '2,14p' "$0"; exit 1 ;;
esac
