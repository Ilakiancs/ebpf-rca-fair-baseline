#!/bin/bash
# Run inside the VM as root. Injects one fault into one Online Boutique service and blocks until it ends.
#
#   inject.sh cpu      <service> <load%>   <seconds>
#       CPU stress inside the service's own container cgroup (like Chaos Mesh StressChaos).
#       The service's CPU usage and throttling rise, so application metrics should see it.
#
#   inject.sh neighbor <service> <workers>[x<load%>] <seconds>      e.g. 1x25, 3 (= 3x100)
#       A noisy neighbour: the service's threads are pinned to one CPU and stress-ng workers,
#       outside the pod, are pinned to that same CPU. The service waits for CPU while its own
#       usage does not rise, so this tests what PSI and eBPF see that cAdvisor-style metrics miss.
#
#   inject.sh delay    <service> <ms>      <seconds>
#   inject.sh loss     <service> <pct>     <seconds>
#       netem on the service pod's eth0: its outgoing packets are delayed or dropped.
#       PSI has no network signal; this tests eBPF TCP probes against /proc/net/snmp and ss.
#
#   inject.sh bdelay   <service> <ms>x<on s>   <seconds>      e.g. 100x0.5
#   inject.sh bloss    <service> <pct>x<on s>  <seconds>
#       Bursty versions: netem on for <on s> at the start of every 10 s (PERIOD), off otherwise.
#
# Added for the multi-node (AWS) experiments; run on the node that hosts the service's pod:
#   inject.sh mem      <service> <MiB room> <seconds>
#       Memory pressure inside the service's container cgroup: memory.high is set to current usage
#       plus <MiB room>, and a reader inside the cgroup streams a 512 MiB file over and over, so
#       its page cache keeps filling the cgroup up to memory.high and the kernel reclaims
#       continuously (a log- or cache-heavy pod at its memory limit). Page cache is reclaimable,
#       so usage stays near the limit instead of far over it. Undone on exit.
#   inject.sh throttle <service> <pct>     <seconds>
#       CPU quota: cpu.max of the container is cut to <pct>% of its current quota.
#   inject.sh io       <service> <MB/s>    <seconds>
#       I/O saturation in the service's cgroup: io.max limits it to <MB/s> of writes on the root
#       disk and a direct-I/O writer runs inside it (a sidecar or log writer hitting the pod's limit).
#   inject.sh culprit  <service> <workers> <seconds>
#       Noisy neighbour as a pod: a pod labelled app=noisy with <workers> busy loops starts on the
#       same node, and its processes and the service's are pinned to the same CPU. The culprit is
#       a pod, so the analysis can ask which sources point at it rather than at the victim.
set -euo pipefail
FAULT="$1"; SVC="$2"; LEVEL="$3"; SECS="$4"
K="k3s kubectl"

uid=$($K get pod -n default -l app="$SVC" -o jsonpath='{.items[0].metadata.uid}')
[ -n "$uid" ] || { echo "no pod for service $SVC" >&2; exit 1; }
uid_us=${uid//-/_}
pod_cg=$(find /sys/fs/cgroup/kubepods* -type d \( -name "*pod${uid_us}*" -o -name "pod${uid}" \) 2>/dev/null | awk '{print length, $0}' | sort -n | head -1 | cut -d' ' -f2-)
[ -n "$pod_cg" ] || { echo "no cgroup for pod $uid" >&2; exit 1; }

# The service container is the child cgroup whose processes are not the pause container.
app_cg=""
for d in "$pod_cg"/*/; do
  [ -f "$d/cgroup.procs" ] || continue
  for pid in $(cat "$d/cgroup.procs"); do
    if [ "$(cat /proc/$pid/comm 2>/dev/null)" != "pause" ]; then app_cg="${d%/}"; break 2; fi
  done
done
[ -n "$app_cg" ] || { echo "no app container under $pod_cg" >&2; exit 1; }

# The pod's network namespace is held by its pause container, which survives app restarts;
# entering it through the pause process lets netem faults be removed even if the app restarts.
netns_pid=""
for d in "$pod_cg"/*/; do
  [ -f "$d/cgroup.procs" ] || continue
  for p in $(cat "$d/cgroup.procs"); do
    if [ "$(cat /proc/$p/comm 2>/dev/null)" = "pause" ]; then netns_pid=$p; break 2; fi
  done
done
[ -n "$netns_pid" ] || netns_pid=$(head -1 "$app_cg/cgroup.procs")

case "$FAULT" in
  cpu)
    # The shell joins the container cgroup, then execs stress-ng so all workers start inside it.
    bash -c "echo \$\$ > '$app_cg/cgroup.procs' && exec stress-ng --cpu 2 --cpu-load $LEVEL --timeout ${SECS}s --quiet"
    ;;
  neighbor)
    ncpu=$(nproc); cpu=$((ncpu - 1))
    pids=$(cat "$app_cg/cgroup.procs")
    restore() { for p in $pids; do taskset -a -p -c "0-$((ncpu - 1))" "$p" >/dev/null 2>&1 || true; done; }
    trap restore EXIT
    workers=${LEVEL%%x*}
    load=100; [[ "$LEVEL" == *x* ]] && load=${LEVEL#*x}
    for p in $pids; do taskset -a -p -c "$cpu" "$p" >/dev/null; done
    stress-ng --cpu "$workers" --cpu-load "$load" --taskset "$cpu" --timeout "${SECS}s" --quiet
    ;;
  delay|loss)
    # netem on the pod's own eth0 (inside its network namespace): every packet the service sends
    # is delayed or dropped, like Chaos Mesh NetworkChaos. Removed again on exit.
    pid=$netns_pid
    if [ "$FAULT" = delay ]; then spec="delay ${LEVEL}ms"; else spec="loss ${LEVEL}%"; fi
    trap 'nsenter -t "$pid" -n tc qdisc del dev eth0 root 2>/dev/null || true' EXIT
    nsenter -t "$pid" -n tc qdisc add dev eth0 root netem $spec
    nsenter -t "$pid" -n tc qdisc show dev eth0
    sleep "$SECS"
    ;;
  bdelay|bloss)
    # Bursty netem: <amount>x<on seconds>, switched on at the start of every PERIOD (10 s).
    # Bursts shorter than the 5 s collection interval test polled snapshots against eBPF.
    pid=$netns_pid
    amount=${LEVEL%%x*}; on=${LEVEL#*x}; period=${PERIOD:-10}
    if [ "$FAULT" = bdelay ]; then spec="delay ${amount}ms"; else spec="loss ${amount}%"; fi
    trap 'nsenter -t "$pid" -n tc qdisc del dev eth0 root 2>/dev/null || true' EXIT
    # TOGGLE=del (pilot 3): add/delete netem per burst. Deleting drops queued packets, so bursty
    # delay also caused some loss. TOGGLE=change (confirmation run): keep one netem with a large
    # queue limit and switch it between the fault and 0 ms / 0%, so nothing queued is dropped.
    toggle=${TOGGLE:-del}; off="delay 0ms"; [ "$FAULT" = bloss ] && off="loss 0%"
    [ "$toggle" = change ] && nsenter -t "$pid" -n tc qdisc add dev eth0 root netem $off limit 100000
    end=$(( $(date +%s) + SECS )); bursts=0
    while [ "$(date +%s)" -lt "$end" ]; do
      start=$(date +%s.%N)
      if [ "$toggle" = change ]; then
        nsenter -t "$pid" -n tc qdisc change dev eth0 root netem $spec limit 100000
        sleep "$on"
        nsenter -t "$pid" -n tc qdisc change dev eth0 root netem $off limit 100000
      else
        nsenter -t "$pid" -n tc qdisc add dev eth0 root netem $spec
        sleep "$on"
        nsenter -t "$pid" -n tc qdisc del dev eth0 root
      fi
      bursts=$((bursts + 1))
      rest=$(echo "$period - ($(date +%s.%N) - $start)" | bc)
      [ "$(echo "$rest > 0" | bc)" = 1 ] && sleep "$rest"
    done
    echo "$bursts bursts of '$spec' for ${on}s every ${period}s (toggle: $toggle)"
    ;;
  mem)
    f=/var/tmp/memfault.dat
    [ -f "$f" ] || dd if=/dev/zero of="$f" bs=1M count=512 status=none
    dd if="$f" iflag=nocache count=0 status=none   # evict it, so the reader's cache is charged to the victim
    cur=$(cat "$app_cg/memory.current"); old_high=$(cat "$app_cg/memory.high")
    high=$((cur + LEVEL * 1048576))
    trap 'echo "$old_high" > "$app_cg/memory.high" 2>/dev/null || true; kill $rpid 2>/dev/null || true' EXIT
    echo "$high" > "$app_cg/memory.high"
    echo "memory.current $cur, memory.high $high (${LEVEL} MiB room; was $old_high)"
    bash -c "echo \$\$ > '$app_cg/cgroup.procs' && end=\$((\$(date +%s) + $SECS)); while [ \$(date +%s) -lt \$end ]; do cat '$f' > /dev/null; done" &
    rpid=$!
    wait "$rpid" || true
    ;;
  throttle)
    read -r quota period < "$app_cg/cpu.max"
    [ "$quota" = max ] && quota=$period
    new=$((quota * LEVEL / 100)); [ "$new" -lt 1000 ] && new=1000
    trap "echo '$(cat "$app_cg/cpu.max")' > '$app_cg/cpu.max'" EXIT
    echo "$new $period" > "$app_cg/cpu.max"
    echo "cpu.max $(cat "$app_cg/cpu.max") (quota cut to ${LEVEL}%)"
    sleep "$SECS"
    ;;
  io)
    dev=$(lsblk -no PKNAME "$(findmnt -no SOURCE /)" 2>/dev/null | head -1)
    majmin=$(cat "/sys/block/${dev}/dev")
    bps=$((LEVEL * 1000000))
    trap "echo '$majmin wbps=max' > '$app_cg/io.max'; rm -rf /var/tmp/iofault" EXIT
    echo "$majmin wbps=$bps" > "$app_cg/io.max"
    mkdir -p /var/tmp/iofault
    echo "io.max: $(cat "$app_cg/io.max")"
    bash -c "echo \$\$ > '$app_cg/cgroup.procs' && cd /var/tmp/iofault && exec stress-ng --hdd 2 --hdd-opts direct --hdd-bytes 64M --timeout ${SECS}s --quiet" || true
    ;;
  culprit)
    node=$($K get pod -n default -l app="$SVC" -o jsonpath='{.items[0].spec.nodeName}')
    ncpu=$(nproc); cpu=$((ncpu - 1))
    pids=$(cat "$app_cg/cgroup.procs")
    cleanup() {
      for p in $pids; do taskset -a -p -c "0-$((ncpu - 1))" "$p" >/dev/null 2>&1 || true; done
      $K delete pod noisy -n default --grace-period=0 --force >/dev/null 2>&1 || true
    }
    trap cleanup EXIT
    $K run noisy -n default --image=docker.io/library/busybox:1.36 --image-pull-policy=IfNotPresent \
      --labels=app=noisy --restart=Never --overrides="{\"spec\":{\"nodeName\":\"$node\",\"terminationGracePeriodSeconds\":0}}" \
      -- sh -c "i=0; while [ \$i -lt $LEVEL ]; do (while :; do :; done) & i=\$((i+1)); done; wait" >/dev/null
    $K wait --for=condition=Ready pod/noisy -n default --timeout=60s >/dev/null
    nuid=$($K get pod noisy -n default -o jsonpath='{.metadata.uid}')
    ncg=$(find /sys/fs/cgroup/kubepods* -type d \( -name "*pod${nuid//-/_}*" -o -name "pod${nuid}" \) | head -1)
    for p in $pids; do taskset -a -p -c "$cpu" "$p" >/dev/null; done
    for p in $(cat $(find "$ncg" -name cgroup.procs)); do taskset -a -p -c "$cpu" "$p" >/dev/null 2>&1 || true; done
    echo "noisy pod on $node with $LEVEL loops, pinned with the service to CPU $cpu"
    sleep "$SECS"
    ;;
  *)
    echo "unknown fault: $FAULT" >&2; exit 1 ;;
esac
