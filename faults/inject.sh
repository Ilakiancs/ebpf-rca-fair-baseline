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
  *)
    echo "unknown fault: $FAULT" >&2; exit 1 ;;
esac
