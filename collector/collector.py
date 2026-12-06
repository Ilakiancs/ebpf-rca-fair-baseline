#!/usr/bin/env python3
"""Per-pod telemetry collector for the pilot. Run as root inside the VM.

Every 5 s (driven by the bpftrace flush) it writes one row per pod and metric to a CSV:
    time, service, pod, metric, value

Metric groups, matching the proposal's telemetry arms:
  A0 application/container : cpu_usage, mem_bytes, net_rx_bps, net_tx_bps   (what cAdvisor reports)
  cheap kernel counters    : psi_cpu_some, psi_cpu_full, psi_mem_some, psi_io_some, throttled_frac,
                             tcp_retrans_per_s, tcp_retrans_ratio   (the pod netns's /proc/net/snmp)
  socket polling           : ss_rtt_mean_ms, ss_rtt_max_ms   (ss -ti in the pod netns at each 5 s tick; no eBPF)
                             ss1_rtt_mean_ms, ss1_rtt_max_ms (the same, polled every 1 s in a thread and
                             summarised per 5 s window: mean of sample means, max of sample maxima)
  eBPF signals             : runq_mean_us, runq_max_us, runq_slow_per_s, runq_wait_per_s,
                             ebpf_srtt_mean_us, ebpf_srtt_max_us, ebpf_rtx_per_s

cgroup counters are read from the pod-level cgroup; run-queue values are summed over the pod's
threads; TCP values are per network namespace, which is one per pod.
"""
import argparse
import csv
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

CG_ROOT = "/sys/fs/cgroup"
UID_RE = re.compile(r"pod([0-9a-f]{8}[-_][0-9a-f]{4}[-_][0-9a-f]{4}[-_][0-9a-f]{4}[-_][0-9a-f]{12})")
HERE = os.path.dirname(os.path.abspath(__file__))


def norm_uid(raw):
    return raw.replace("_", "-")


def list_pods():
    """uid -> (pod name, service). Service = the pod's 'app' label (Online Boutique convention)."""
    out = subprocess.run(["k3s", "kubectl", "get", "pods", "-n", "default", "-o", "json"],
                         capture_output=True, text=True, check=True).stdout
    pods = {}
    for item in json.loads(out)["items"]:
        meta = item["metadata"]
        pods[meta["uid"]] = (meta["name"], meta.get("labels", {}).get("app", meta["name"]))
    return pods


def find_pod_cgroups():
    """uid -> pod-level cgroup directory (the shallowest directory naming the pod)."""
    found = {}
    for top in ("kubepods.slice", "kubepods"):
        base = os.path.join(CG_ROOT, top)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, _ in os.walk(base):
            m = UID_RE.search(os.path.basename(dirpath))
            if m:
                found.setdefault(norm_uid(m.group(1)), dirpath)
                dirnames[:] = []  # do not descend into containers
    return found


def read_kv(path):
    vals = {}
    try:
        with open(path) as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2:
                    vals[parts[0]] = int(parts[1])
    except OSError:
        pass
    return vals


def read_psi_total(path, kind):
    """Cumulative stall time in microseconds for 'some' or 'full' from a *.pressure file."""
    try:
        with open(path) as f:
            for line in f:
                if line.startswith(kind):
                    return int(line.rsplit("total=", 1)[1])
    except (OSError, IndexError, ValueError):
        pass
    return None


def read_int(path):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def any_pid(cg_dir):
    for dirpath, _, files in os.walk(cg_dir):
        if "cgroup.procs" in files:
            try:
                with open(os.path.join(dirpath, "cgroup.procs")) as f:
                    for line in f:
                        if line.strip():
                            return int(line)
            except OSError:
                continue
    return None


def read_netdev(pid):
    rx = tx = 0
    try:
        with open(f"/proc/{pid}/net/dev") as f:
            for line in f.readlines()[2:]:
                name, data = line.split(":", 1)
                if name.strip() == "lo":
                    continue
                fields = data.split()
                rx += int(fields[0])
                tx += int(fields[8])
    except (OSError, ValueError, IndexError):
        return None
    return rx, tx


SS_RTT_RE = re.compile(r"\brtt:([\d.]+)/")


def read_snmp_tcp(pid):
    """(RetransSegs, OutSegs) from the pod netns's /proc/<pid>/net/snmp."""
    try:
        with open(f"/proc/{pid}/net/snmp") as f:
            tcp = [line.split()[1:] for line in f if line.startswith("Tcp:")]
        vals = dict(zip(tcp[0], tcp[1]))
        return int(vals["RetransSegs"]), int(vals["OutSegs"])
    except (OSError, IndexError, KeyError, ValueError):
        return None


def ss_rtts(pid):
    """Smoothed RTT (ms) of each established TCP socket in the pod netns, by polling ss."""
    try:
        out = subprocess.run(["nsenter", "-t", str(pid), "-n", "ss", "-tinH", "state", "established"],
                             capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [float(v) for v in SS_RTT_RE.findall(out)]


def netns_inode(pid):
    try:
        return os.stat(f"/proc/{pid}/ns/net").st_ino
    except OSError:
        return None


def cgroup_counters(cg_dir):
    """Cumulative counters for one pod; rates are computed from successive samples."""
    stat = read_kv(os.path.join(cg_dir, "cpu.stat"))
    c = {
        "usage_usec": stat.get("usage_usec"),
        "nr_periods": stat.get("nr_periods"),
        "nr_throttled": stat.get("nr_throttled"),
        "psi_cpu_some": read_psi_total(os.path.join(cg_dir, "cpu.pressure"), "some"),
        "psi_cpu_full": read_psi_total(os.path.join(cg_dir, "cpu.pressure"), "full"),
        "psi_mem_some": read_psi_total(os.path.join(cg_dir, "memory.pressure"), "some"),
        "psi_io_some": read_psi_total(os.path.join(cg_dir, "io.pressure"), "some"),
        "mem_bytes": read_int(os.path.join(cg_dir, "memory.current")),
    }
    pid = any_pid(cg_dir)
    net = read_netdev(pid) if pid else None
    c["net_rx"], c["net_tx"] = net if net else (None, None)
    snmp = read_snmp_tcp(pid) if pid else None
    c["tcp_retrans"], c["tcp_out"] = snmp if snmp else (None, None)
    rtts = ss_rtts(pid) if pid else []
    c["ss_rtt_mean_ms"] = sum(rtts) / len(rtts) if rtts else None
    c["ss_rtt_max_ms"] = max(rtts) if rtts else None
    c["netns"] = netns_inode(pid) if pid else None
    c["pid"] = pid
    return c


class FastSS(threading.Thread):
    """Polls ss in every pod netns once per interval; the main loop takes the samples each tick."""

    def __init__(self, interval=1.0):
        super().__init__(daemon=True)
        self.interval = interval
        self.lock = threading.Lock()
        self.pids = {}
        self.samples = {}

    def set_pids(self, pids):
        with self.lock:
            self.pids = dict(pids)

    def take(self):
        with self.lock:
            out, self.samples = self.samples, {}
        return out

    def run(self):
        while True:
            t0 = time.time()
            with self.lock:
                pids = dict(self.pids)
            for uid, pid in pids.items():
                r = ss_rtts(pid)
                if r:
                    with self.lock:
                        self.samples.setdefault(uid, []).append((sum(r) / len(r), max(r)))
            time.sleep(max(0.0, self.interval - (time.time() - t0)))


def fast_ss_metrics(samples):
    if not samples:
        return {"ss1_rtt_mean_ms": None, "ss1_rtt_max_ms": None}
    return {"ss1_rtt_mean_ms": sum(m for m, _ in samples) / len(samples),
            "ss1_rtt_max_ms": max(x for _, x in samples)}


def rates(prev, cur, dt):
    """Turn two counter samples into per-second metrics."""
    out = {"mem_bytes": cur["mem_bytes"]}

    def d(key):
        if prev.get(key) is None or cur.get(key) is None:
            return None
        return cur[key] - prev[key]

    du = d("usage_usec")
    out["cpu_usage"] = du / 1e6 / dt if du is not None else None
    for key in ("psi_cpu_some", "psi_cpu_full", "psi_mem_some", "psi_io_some"):
        v = d(key)
        out[key] = v / 1e6 / dt if v is not None else None  # fraction of wall time stalled
    periods, throttled = d("nr_periods"), d("nr_throttled")
    if periods is None or throttled is None:
        out["throttled_frac"] = None
    else:
        out["throttled_frac"] = throttled / periods if periods > 0 else 0.0
    for key, name in (("net_rx", "net_rx_bps"), ("net_tx", "net_tx_bps")):
        v = d(key)
        out[name] = v / dt if v is not None else None
    retrans, segs = d("tcp_retrans"), d("tcp_out")
    out["tcp_retrans_per_s"] = retrans / dt if retrans is not None else None
    if retrans is None or segs is None:
        out["tcp_retrans_ratio"] = None
    else:
        out["tcp_retrans_ratio"] = retrans / segs if segs > 0 else 0.0
    out["ss_rtt_mean_ms"] = cur.get("ss_rtt_mean_ms")  # gauges: no rate
    out["ss_rtt_max_ms"] = cur.get("ss_rtt_max_ms")
    return out


class TidMapper:
    """Maps thread IDs to pod UIDs via /proc/<tid>/cgroup, with a cache refreshed periodically."""

    def __init__(self):
        self.cache = {}

    def uid(self, tid):
        if tid in self.cache:
            return self.cache[tid]
        uid = None
        try:
            with open(f"/proc/{tid}/cgroup") as f:
                m = UID_RE.search(f.read())
                if m:
                    uid = norm_uid(m.group(1))
        except OSError:
            pass
        self.cache[tid] = uid
        return uid

    def reset(self):
        self.cache.clear()


def ebpf_by_pod(maps, mapper, dt):
    agg = {}
    for tid_s, total in maps.get("@sum", {}).items():
        uid = mapper.uid(int(tid_s))
        if uid is None:
            continue
        a = agg.setdefault(uid, {"sum": 0, "cnt": 0, "mx": 0, "slow": 0})
        a["sum"] += total
        a["cnt"] += maps.get("@cnt", {}).get(tid_s, 0)
        a["mx"] = max(a["mx"], maps.get("@mx", {}).get(tid_s, 0))
        a["slow"] += maps.get("@slow", {}).get(tid_s, 0)
    out = {}
    for uid, a in agg.items():
        out[uid] = {
            "runq_mean_us": a["sum"] / a["cnt"] if a["cnt"] else 0.0,
            "runq_max_us": float(a["mx"]),
            "runq_slow_per_s": a["slow"] / dt,
            "runq_wait_per_s": a["sum"] / 1e6 / dt,  # seconds waited per second, comparable to PSI
        }
    return out


def ebpf_net_by_pod(maps, ns2uid, dt):
    """TCP RTT and retransmits per pod, from the netns-keyed maps."""
    out = {}
    for ns, uid in ns2uid.items():
        k = str(ns)
        cnt = maps.get("@rtt_cnt", {}).get(k, 0)
        out[uid] = {
            "ebpf_srtt_mean_us": maps.get("@rtt_sum", {}).get(k, 0) / cnt if cnt else 0.0,
            "ebpf_srtt_max_us": float(maps.get("@rtt_mx", {}).get(k, 0)),
            "ebpf_rtx_per_s": maps.get("@rtx", {}).get(k, 0) / dt,
        }
    return out


EBPF_METRICS = ("runq_mean_us", "runq_max_us", "runq_slow_per_s", "runq_wait_per_s")
EBPF_NET_METRICS = ("ebpf_srtt_mean_us", "ebpf_srtt_max_us", "ebpf_rtx_per_s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="CSV file to write")
    ap.add_argument("--duration", type=float, default=0, help="stop after N seconds (0 = until killed)")
    args = ap.parse_args()

    env = dict(os.environ, BPFTRACE_MAX_MAP_KEYS="65536")
    bt = subprocess.Popen(["bpftrace", "-f", "json", os.path.join(HERE, "kernel_probes.bt")],
                          stdout=subprocess.PIPE, stderr=sys.stderr, text=True, env=env)
    # On SIGTERM/SIGINT, exit through the finally block so bpftrace is stopped too.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        collect(args, bt)
    finally:
        bt.terminate()
        try:
            bt.wait(timeout=10)
        except subprocess.TimeoutExpired:
            bt.kill()


def collect(args, bt):
    mapper = TidMapper()
    pods = list_pods()
    pod_cgs = find_pod_cgroups()
    prev_counters = {uid: cgroup_counters(cg) for uid, cg in pod_cgs.items()}
    fast = FastSS(1.0)
    fast.set_pids({uid: c["pid"] for uid, c in prev_counters.items() if uid in pods and c["pid"]})
    fast.start()
    prev_time = time.time()
    start = prev_time
    maps = {}
    ticks = 0

    with open(args.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "service", "pod", "metric", "value"])
        for line in bt.stdout:
            line = line.strip()
            if not line.startswith("{"):
                continue
            msg = json.loads(line)
            if msg.get("type") == "map":
                maps.update(msg["data"])
                continue
            if not (msg.get("type") == "printf" and "TICK" in msg.get("data", "")):
                continue

            now = time.time()
            dt = now - prev_time
            ticks += 1
            if ticks % 12 == 0:  # once a minute: pick up restarted pods, drop stale thread IDs
                pods = list_pods()
                pod_cgs = find_pod_cgroups()
                mapper.reset()
            ebpf = ebpf_by_pod(maps, mapper, dt)
            curs = {uid: cgroup_counters(cg) for uid, cg in pod_cgs.items() if uid in pods}
            ebpf_net = ebpf_net_by_pod(maps, {c["netns"]: uid for uid, c in curs.items() if c["netns"]}, dt)
            maps = {}
            fast_samples = fast.take()
            fast.set_pids({uid: c["pid"] for uid, c in curs.items() if c["pid"]})

            for uid, cur in curs.items():
                name, service = pods[uid]
                metrics = rates(prev_counters.get(uid, {}), cur, dt)
                prev_counters[uid] = cur
                metrics.update(ebpf.get(uid, dict.fromkeys(EBPF_METRICS, 0.0)))
                metrics.update(ebpf_net.get(uid, dict.fromkeys(EBPF_NET_METRICS, 0.0)))
                metrics.update(fast_ss_metrics(fast_samples.get(uid)))
                for metric, value in metrics.items():
                    if value is not None:
                        w.writerow([f"{now:.3f}", service, name, metric, f"{value:.6g}"])
            f.flush()
            prev_time = now
            if args.duration and now - start >= args.duration:
                break


if __name__ == "__main__":
    main()
