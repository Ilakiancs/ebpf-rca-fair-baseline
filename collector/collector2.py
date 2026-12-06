#!/usr/bin/env python3
"""Per-node collector for the multi-node (AWS) experiments. Run as root on every node.

Differences from collector.py, which ran on the single-node VM:
  - One instance per node, covering the pods on that node (their cgroups are local).
  - Ticks every TICK seconds (default 1 s) instead of 5 s, so causal methods get enough samples;
    the analysis rebuilds 5 s windows from the 1 s rows (analysis/resample.py).
  - eBPF comes from the CO-RE collector (core/build/core_collector -x), which was checked against
    kernel_probes.bt (core/validate.py), instead of bpftrace.
  - `ss` is polled at every tick. ss1_rtt_* is that 1 s sample; ss_rtt_* (the 5 s polling arm) is
    the sample taken at every fifth tick only, so it keeps the blind spots of 5 s polling.

Same metric names as collector.py for every metric that existed there, plus (for the new faults):
  counters (no eBPF): psi_mem_full, psi_io_full, throttled_us_per_s (cpu.stat throttled_usec),
                      mem_high_per_s, mem_max_per_s (memory.events: times the memory.high /
                      memory.max limit was hit)
  eBPF:               offcpu_blocked_per_s (seconds per second that the pod's threads spent
                      blocked: uninterruptible, stopped or frozen), offcpu_blocked_max_us (longest
                      such interval), reclaim_per_s (seconds per second spent in memory reclaim)

Output CSV: time, service, pod, metric, value  (the format of collector.py)
Usage: collector2.py --out FILE [--tick 1] [--duration S]
"""
import argparse
import csv
import json
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import collector as col  # noqa: E402

CORE = os.path.join(HERE, "core", "build", "core_collector")
SS5_EVERY = 5  # ticks


def extra_counters(cg_dir):
    stat = col.read_kv(os.path.join(cg_dir, "cpu.stat"))
    ev = col.read_kv(os.path.join(cg_dir, "memory.events"))
    return {
        "throttled_usec": stat.get("throttled_usec"),
        "psi_mem_full": col.read_psi_total(os.path.join(cg_dir, "memory.pressure"), "full"),
        "psi_io_full": col.read_psi_total(os.path.join(cg_dir, "io.pressure"), "full"),
        "mem_high_events": ev.get("high"),
        "mem_max_events": ev.get("max"),
    }


def extra_rates(prev, cur, dt):
    def d(key):
        if prev.get(key) is None or cur.get(key) is None:
            return None
        return cur[key] - prev[key]
    out = {}
    for key in ("psi_mem_full", "psi_io_full"):
        v = d(key)
        out[key] = v / 1e6 / dt if v is not None else None
    v = d("throttled_usec")
    out["throttled_us_per_s"] = v / dt if v is not None else None
    for key, name in (("mem_high_events", "mem_high_per_s"), ("mem_max_events", "mem_max_per_s")):
        v = d(key)
        out[name] = v / dt if v is not None else None
    return out


def cgroup_map(pod_cgs):
    """cgroup id (inode) of each pod cgroup and every cgroup below it -> pod uid."""
    out = {}
    for uid, cg_dir in pod_cgs.items():
        for root, _, _ in os.walk(cg_dir):
            try:
                out[os.stat(root).st_ino] = uid
            except OSError:
                pass
    return out


def ebpf_metrics(msg, cg2uid, ns2uid, dt):
    out = {}
    agg = {}
    for cg, (s, c, mx, slow) in msg.get("runq", {}).items():
        uid = cg2uid.get(int(cg))
        if uid:
            a = agg.setdefault(uid, [0, 0, 0, 0])
            a[0] += s
            a[1] += c
            a[2] = max(a[2], mx)
            a[3] += slow
    for uid, (s, c, mx, slow) in agg.items():
        out.setdefault(uid, {}).update({
            "runq_mean_us": s / c if c else 0.0, "runq_max_us": float(mx),
            "runq_slow_per_s": slow / dt, "runq_wait_per_s": s / 1e6 / dt})
    for ns, (s, c, mx, rtx) in msg.get("tcp", {}).items():
        uid = ns2uid.get(int(ns))
        if uid:
            out.setdefault(uid, {}).update({
                "ebpf_srtt_mean_us": s / c if c else 0.0, "ebpf_srtt_max_us": float(mx),
                "ebpf_rtx_per_s": rtx / dt})
    agg = {}
    for cg, (bs, bc, bmx, rs, rc) in msg.get("off", {}).items():
        uid = cg2uid.get(int(cg))
        if uid:
            a = agg.setdefault(uid, [0, 0, 0])
            a[0] += bs
            a[1] = max(a[1], bmx)
            a[2] += rs
    for uid, (bs, bmx, rs) in agg.items():
        out.setdefault(uid, {}).update({
            "offcpu_blocked_per_s": bs / 1e6 / dt, "offcpu_blocked_max_us": float(bmx),
            "reclaim_per_s": rs / 1e6 / dt})
    return out


EBPF_ZERO = dict.fromkeys(("runq_mean_us", "runq_max_us", "runq_slow_per_s", "runq_wait_per_s",
                           "ebpf_srtt_mean_us", "ebpf_srtt_max_us", "ebpf_rtx_per_s",
                           "offcpu_blocked_per_s", "offcpu_blocked_max_us", "reclaim_per_s"), 0.0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tick", type=float, default=1.0)
    ap.add_argument("--duration", type=float, default=0)
    args = ap.parse_args()
    core = subprocess.Popen([CORE, "-x", str(args.tick)], stdout=subprocess.PIPE, stderr=sys.stderr, text=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        run(args, core)
    finally:
        core.terminate()
        try:
            core.wait(timeout=10)
        except subprocess.TimeoutExpired:
            core.kill()


def run(args, core):
    for line in core.stdout:  # wait until every probe is attached
        if line.startswith('{"ready"'):
            break
    pods = col.list_pods()
    pod_cgs = {u: c for u, c in col.find_pod_cgroups().items() if u in pods}
    cg2uid = cgroup_map(pod_cgs)
    prev = {u: {**col.cgroup_counters(c), **extra_counters(c)} for u, c in pod_cgs.items()}
    prev_time = start = time.time()
    ticks = 0
    with open(args.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "service", "pod", "metric", "value"])
        for line in core.stdout:
            if not line.startswith('{"t"'):
                continue
            msg = json.loads(line)
            now = time.time()
            dt = now - prev_time
            ticks += 1
            if ticks % 30 == 0:  # pick up restarted or rescheduled pods
                pods = col.list_pods()
                pod_cgs = {u: c for u, c in col.find_pod_cgroups().items() if u in pods}
                cg2uid = cgroup_map(pod_cgs)
            curs = {}
            for uid, cg in pod_cgs.items():
                try:
                    curs[uid] = {**col.cgroup_counters(cg), **extra_counters(cg)}
                except OSError:  # pod went away between listing and reading
                    pass
            ns2uid = {c["netns"]: u for u, c in curs.items() if c.get("netns")}
            ebpf = ebpf_metrics(msg, cg2uid, ns2uid, dt)
            for uid, cur in curs.items():
                p = prev.get(uid, {})
                m = col.rates(p, cur, dt)
                m.update(extra_rates(p, cur, dt))
                # One ss sample per tick: it is the 1 s polling arm; every fifth one is the 5 s arm.
                m["ss1_rtt_mean_ms"], m["ss1_rtt_max_ms"] = m["ss_rtt_mean_ms"], m["ss_rtt_max_ms"]
                if ticks % SS5_EVERY:
                    m["ss_rtt_mean_ms"] = m["ss_rtt_max_ms"] = None
                m.update(EBPF_ZERO)
                m.update(ebpf.get(uid, {}))
                prev[uid] = cur
                name, service = pods[uid]
                for metric, value in m.items():
                    if value is not None:
                        w.writerow([f"{now:.3f}", service, name, metric, f"{value:.6g}"])
            f.flush()
            prev_time = now
            if args.duration and now - start >= args.duration:
                break


if __name__ == "__main__":
    main()
