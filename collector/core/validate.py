#!/usr/bin/env python3
"""Check that the new collectors measure what the old ones did, on the live application.

1. core_collector (CO-RE, tracepoints, per-cgroup in kernel) and kernel_probes.bt (bpftrace,
   per-thread) run at the same time for SECONDS. Per pod, the totals over the window (run-queue
   wake-ups, wait time, slow wake-ups, received TCP segments, retransmits) and the maxima are
   compared. Both see the same events, so differences come from tick alignment at the edges.
2. sockdiag and `ss -tinH state established` are run back to back for each pod, ROUNDS times;
   the number of sockets and the mean and max smoothed RTT are compared.

Run as root in the VM:  validate.py [seconds=60] [rounds=5]
Prints a table and writes validate.json next to this script.
"""
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import collector as col  # noqa: E402

BUILD = os.path.join(HERE, "build")


def pod_maps():
    """cgroup id -> pod uid (pod cgroup and every container cgroup below it), netns inode -> uid."""
    pods = col.list_pods()
    cg2uid, ns2uid, pids = {}, {}, {}
    for uid, cg_dir in col.find_pod_cgroups().items():
        if uid not in pods:
            continue
        for root, dirs, _ in os.walk(cg_dir):
            cg2uid[os.stat(root).st_ino] = uid
        pid = col.any_pid(cg_dir)
        if pid:
            pids[uid] = pid
            ns = col.netns_inode(pid)
            if ns:
                ns2uid[ns] = uid
    return pods, cg2uid, ns2uid, pids


def read_lines(proc, sink, stop):
    for line in proc.stdout:
        if stop.is_set():
            break
        if line.startswith("{"):
            sink.append((time.time(), json.loads(line)))


def compare_ebpf(seconds, cg2uid, ns2uid):
    env = dict(os.environ, BPFTRACE_MAX_MAP_KEYS="65536")
    bt = subprocess.Popen(["bpftrace", "-f", "json", os.path.join(HERE, "..", "kernel_probes.bt")],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
    core = subprocess.Popen([os.path.join(BUILD, "core_collector"), "5"], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    bt_lines, core_lines, stop = [], [], threading.Event()
    threads = [threading.Thread(target=read_lines, args=(p, s, stop), daemon=True)
               for p, s in ((bt, bt_lines), (core, core_lines))]
    for t in threads:
        t.start()
    # Wait until both are attached, then measure a common window.
    t_wait = time.time()
    while not (any(m.get("type") == "printf" for _, m in bt_lines) and any(m.get("ready") for _, m in core_lines)):
        if time.time() - t_wait > 120:
            raise SystemExit("collectors did not start")
        time.sleep(0.5)
    t0 = time.time()
    time.sleep(seconds)
    t1 = time.time()
    stop.set()
    for p in (bt, core):
        p.terminate()
    mapper = col.TidMapper()
    tot = {}

    def acc(src, uid, key, val, how="sum"):
        d = tot.setdefault((src, uid), {})
        d[key] = max(d.get(key, 0), val) if how == "max" else d.get(key, 0) + val

    # bpftrace prints each map, then TICK: group map messages into ticks.
    tick, maps = [], {}
    for ts, m in bt_lines:
        if m.get("type") == "map":
            maps.update(m["data"])
        elif m.get("type") == "printf" and "TICK" in m.get("data", ""):
            tick.append((ts, maps))
            maps = {}
    for ts, maps in tick:
        if not (t0 + 5 <= ts <= t1):
            continue
        for tid, s in maps.get("@sum", {}).items():
            uid = mapper.uid(int(tid))
            if uid:
                acc("bt", uid, "runq_sum_us", s)
                acc("bt", uid, "runq_cnt", maps.get("@cnt", {}).get(tid, 0))
                acc("bt", uid, "runq_slow", maps.get("@slow", {}).get(tid, 0))
                acc("bt", uid, "runq_max_us", maps.get("@mx", {}).get(tid, 0), "max")
        for ns, uid in ns2uid.items():
            k = str(ns)
            acc("bt", uid, "rtt_cnt", maps.get("@rtt_cnt", {}).get(k, 0))
            acc("bt", uid, "rtt_sum_us", maps.get("@rtt_sum", {}).get(k, 0))
            acc("bt", uid, "rtt_max_us", maps.get("@rtt_mx", {}).get(k, 0), "max")
            acc("bt", uid, "rtx", maps.get("@rtx", {}).get(k, 0))
    for ts, m in core_lines:
        if "t" not in m or not (t0 + 5 <= ts <= t1):
            continue
        for cg, (s, c, mx, slow) in m["runq"].items():
            uid = cg2uid.get(int(cg))
            if uid:
                acc("core", uid, "runq_sum_us", s)
                acc("core", uid, "runq_cnt", c)
                acc("core", uid, "runq_slow", slow)
                acc("core", uid, "runq_max_us", mx, "max")
        for ns, (s, c, mx, rtx) in m["tcp"].items():
            uid = ns2uid.get(int(ns))
            if uid:
                acc("core", uid, "rtt_cnt", c)
                acc("core", uid, "rtt_sum_us", s)
                acc("core", uid, "rtt_max_us", mx, "max")
                acc("core", uid, "rtx", rtx)
    return tot, len([1 for ts, _ in tick if t0 + 5 <= ts <= t1]), \
        len([1 for ts, m in core_lines if "t" in m and t0 + 5 <= ts <= t1])


def compare_sockets(pids, rounds):
    rows = []
    args = [os.path.join(BUILD, "sockdiag"), "1", "0.1"] + [str(p) for p in pids.values()]
    for _ in range(rounds):
        for uid, pid in pids.items():
            ss = col.ss_rtts(pid)
            out = subprocess.run(args[:3] + [str(pid)], capture_output=True, text=True).stdout
            line = [json.loads(x) for x in out.splitlines() if x.startswith('{"t"')][0]
            n, mean, mx = line["pods"][str(pid)]
            rows.append({"uid": uid, "ss_n": len(ss), "ss_mean_ms": sum(ss) / len(ss) if ss else 0.0,
                         "ss_max_ms": max(ss) if ss else 0.0, "nl_n": n, "nl_mean_ms": mean, "nl_max_ms": mx})
        time.sleep(1)
    return rows


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 60
    rounds = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    pods, cg2uid, ns2uid, pids = pod_maps()
    tot, n_bt, n_core = compare_ebpf(seconds, cg2uid, ns2uid)
    keys = ["runq_cnt", "runq_sum_us", "runq_slow", "runq_max_us", "rtt_cnt", "rtt_sum_us", "rtt_max_us", "rtx"]
    print(f"eBPF: {n_bt} bpftrace ticks, {n_core} CO-RE ticks in the common window")
    print(f"{'pod':24s} " + " ".join(f"{k:>22s}" for k in keys))
    ratios = {k: [] for k in keys}
    for uid in sorted(pods, key=lambda u: pods[u][1]):
        b, c = tot.get(("bt", uid), {}), tot.get(("core", uid), {})
        cells = []
        for k in keys:
            bv, cv = b.get(k, 0), c.get(k, 0)
            if bv:
                ratios[k].append(cv / bv)
            cells.append(f"{bv:>10.0f}/{cv:<11.0f}")
        print(f"{pods[uid][1][:24]:24s} " + " ".join(cells))
    summary = {k: (round(min(v), 3), round(sorted(v)[len(v) // 2], 3), round(max(v), 3)) if v else None
               for k, v in ratios.items()}
    print("\nCO-RE / bpftrace ratio per pod (min, median, max):")
    for k, v in summary.items():
        print(f"  {k:12s} {v}")
    rows = compare_sockets(pids, rounds)
    import statistics as st
    dn = [r["nl_n"] - r["ss_n"] for r in rows]
    dm = [r["nl_mean_ms"] - r["ss_mean_ms"] for r in rows if r["ss_n"] and r["nl_n"]]
    print(f"\nsockets: {len(rows)} pod polls; sock_diag minus ss socket count: median {st.median(dn)}, "
          f"range {min(dn)}..{max(dn)}; mean RTT difference median {st.median(dm):+.3f} ms, "
          f"range {min(dm):+.3f}..{max(dm):+.3f} ms")
    with open(os.path.join(HERE, "validate.json"), "w") as f:
        json.dump({"ebpf_ratio_min_median_max": summary, "ebpf_ticks": [n_bt, n_core],
                   "totals": {f"{s}:{pods[u][1] if u in pods else u}": v for (s, u), v in tot.items()}, "sockets": rows}, f, indent=1)


if __name__ == "__main__":
    main()
