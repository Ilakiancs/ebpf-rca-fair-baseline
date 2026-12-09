#!/usr/bin/env python3
"""Runs ONE telemetry source on its own, exactly as the collector does, and reports what it cost.

Modes (all poll every Online Boutique pod, the same way collector.py does):
  none      nothing (idle baseline)
  counters  every 5 s: cpu.stat, PSI (cpu/memory/io), memory.current, /proc/<pid>/net/dev and net/snmp
  ss5       every 5 s: `nsenter ... ss -tinH` in each pod's network namespace
  ss1       every 1 s: the same, as the 1 s polling arm does
  ebpf      bpftrace kernel_probes.bt, with the collector's map parsing and thread-to-pod mapping
  sockdiag5 every 5 s: core/build/sockdiag, one long-running netlink sock_diag poller for all pods
  sockdiag1 every 1 s: the same
  sockdiag01 every 100 ms: the same (Block S; with per-namespace TCP hash tables)
  ebpf_core core/build/core_collector (CO-RE, stable tracepoints, per-cgroup aggregation in the
            kernel), with the per-tick mapping of cgroup ids and netns inodes to pods
  ebpf_core1 the same with 1 s ticks, as collector2.py runs it on AWS

Prints one JSON line: CPU time used by this process and its children (user, sys), and for ebpf the
in-kernel run time and run count of the BPF programs (needs kernel.bpf_stats_enabled=1).
Run as root inside the VM:  overhead_load.py <mode> <seconds>
"""
import json
import os
import resource
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collector as col  # noqa: E402


def pods_and_pids():
    pods = col.list_pods()
    return {uid: col.any_pid(cg) for uid, cg in col.find_pod_cgroups().items() if uid in pods}


def read_counters(cg_dir, pid):
    """The non-eBPF counter reads of collector.cgroup_counters, without the ss call."""
    col.read_kv(os.path.join(cg_dir, "cpu.stat"))
    for f, kinds in (("cpu.pressure", ("some", "full")), ("memory.pressure", ("some",)), ("io.pressure", ("some",))):
        for k in kinds:
            col.read_psi_total(os.path.join(cg_dir, f), k)
    col.read_int(os.path.join(cg_dir, "memory.current"))
    if pid:
        col.read_netdev(pid)
        col.read_snmp_tcp(pid)
        col.netns_inode(pid)


def bpf_prog_stats(prog_ids):
    """Sum of run_time_ns and run_cnt over the given BPF program ids."""
    out = subprocess.run(["bpftool", "-j", "prog", "show"], capture_output=True, text=True).stdout
    ns = cnt = 0
    for p in json.loads(out or "[]"):
        if p.get("id") in prog_ids:
            ns += p.get("run_time_ns", 0)
            cnt += p.get("run_cnt", 0)
    return ns, cnt


def bpf_prog_ids():
    out = subprocess.run(["bpftool", "-j", "prog", "show"], capture_output=True, text=True).stdout
    return {p["id"] for p in json.loads(out or "[]")}


def usage():
    """(user, sys) CPU seconds of this process plus waited-for children."""
    a, b = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime + b.ru_utime, a.ru_stime + b.ru_stime


def proc_cpu(pid):
    """(user, sys) CPU seconds of a running process, from /proc/<pid>/stat."""
    with open(f"/proc/{pid}/stat") as f:
        fields = f.read().rsplit(")", 1)[1].split()
    hz = os.sysconf("SC_CLK_TCK")
    return int(fields[11]) / hz, int(fields[12]) / hz


SOCKDIAG = {"sockdiag5": "5", "sockdiag1": "1", "sockdiag01": "0.1"}  # mode -> poll interval (s)
CORE_BUILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "core", "build")


def cgroup_map():
    """cgroup id (inode) of every pod cgroup and container cgroup below it -> pod uid."""
    pods = col.list_pods()
    out = {}
    for uid, cg_dir in col.find_pod_cgroups().items():
        if uid in pods:
            for root, _, _ in os.walk(cg_dir):
                out[os.stat(root).st_ino] = uid
    return out


def run_child(cmd, secs, on_line, on_start=None, on_end=None):
    """Run a long-lived collector, measure the window after it prints {"ready":true}.

    Returns (child user s, child sys s, this process user s, sys s, window s). The child's CPU is
    read from /proc while it runs, so its start-up (BPF load and attach) is excluded."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        for line in p.stdout:
            if line.startswith('{"ready"'):
                break
        if on_start:
            on_start()
        c0, u0, t0 = proc_cpu(p.pid), usage(), time.time()
        for line in p.stdout:
            on_line(line)
            if time.time() - t0 >= secs:
                break
        c1, u1, t1 = proc_cpu(p.pid), usage(), time.time()
        if on_end:
            on_end()
    finally:
        p.terminate()
        p.wait(timeout=10)
    return c1[0] - c0[0], c1[1] - c0[1], u1[0] - u0[0], u1[1] - u0[1], t1 - t0


def main():
    mode, secs = sys.argv[1], float(sys.argv[2])
    res = {"mode": mode, "seconds": secs}
    # Setup (pod discovery via kubectl) is common to every mode and excluded from the measurement.
    if mode == "none":
        u0 = usage()
        time.sleep(secs)
    elif mode == "counters":
        cgs = col.find_pod_cgroups()
        pids = pods_and_pids()
        u0 = usage()
        end = time.time() + secs
        while time.time() < end:
            t0 = time.time()
            for uid, pid in pids.items():
                read_counters(cgs[uid], pid)
            time.sleep(max(0.0, 5.0 - (time.time() - t0)))
    elif mode in ("ss5", "ss1"):
        interval = 5.0 if mode == "ss5" else 1.0
        pids = pods_and_pids()
        u0 = usage()
        end = time.time() + secs
        polls = 0
        while time.time() < end:
            t0 = time.time()
            for pid in pids.values():
                if pid:
                    col.ss_rtts(pid)
                    polls += 1
            time.sleep(max(0.0, interval - (time.time() - t0)))
        res["ss_calls"] = polls
    elif mode in SOCKDIAG:
        pids = {u: p for u, p in pods_and_pids().items() if p}
        pid2uid = {str(p): u for u, p in pids.items()}
        polls = [0]

        def on_line(line):
            if line.startswith('{"t"'):
                msg = json.loads(line)
                # The collector's per-poll work: attach each pod's numbers to its uid.
                _ = {pid2uid.get(k): v for k, v in msg["pods"].items()}
                polls[0] += 1

        cmd = [os.path.join(CORE_BUILD, "sockdiag"), SOCKDIAG[mode], "0"] + list(pid2uid)
        cu, cs, uu, us, win = run_child(cmd, secs, on_line)
        res.update(user_s=cu + uu, sys_s=cs + us, window_s=win, polls=polls[0], pods=len(pid2uid))
        print(json.dumps(res))
        return
    elif mode in ("ebpf_core", "ebpf_core1"):
        tick = 5.0 if mode == "ebpf_core" else 1.0
        before = bpf_prog_ids()
        st = {"cg": cgroup_map(), "ticks": 0,
              "ns": {col.netns_inode(p): u for u, p in pods_and_pids().items() if p}}

        def on_start():
            st["ids"] = bpf_prog_ids() - before
            st["s0"] = bpf_prog_stats(st["ids"])

        def on_end():
            st["s1"] = bpf_prog_stats(st["ids"])

        def on_line(line):
            if not line.startswith('{"t"'):
                return
            msg = json.loads(line)
            st["ticks"] += 1
            if st["ticks"] % int(60 / tick) == 0:  # pick up new pods once a minute, as the collector would
                st["cg"] = cgroup_map()
            agg = {}
            for cg, (s, c, mx, slow) in msg["runq"].items():
                uid = st["cg"].get(int(cg))
                if uid:
                    a = agg.setdefault(uid, [0, 0, 0, 0])
                    a[0] += s
                    a[1] += c
                    a[2] = max(a[2], mx)
                    a[3] += slow
            _ = {u: (a[0] / a[1] if a[1] else 0.0, a[2], a[3] / tick, a[0] / 1e6 / tick) for u, a in agg.items()}
            _ = {st["ns"].get(int(ns)): (s / c if c else 0.0, mx, rtx / tick)
                 for ns, (s, c, mx, rtx) in msg["tcp"].items()}

        cu, cs, uu, us, win = run_child([os.path.join(CORE_BUILD, "core_collector"), str(tick)], secs, on_line,
                                        on_start, on_end)
        res.update(user_s=cu + uu, sys_s=cs + us, window_s=win, ticks=st["ticks"], bpf_progs=len(st["ids"]),
                   bpf_run_ns=st["s1"][0] - st["s0"][0], bpf_run_cnt=st["s1"][1] - st["s0"][1])
        print(json.dumps(res))
        return
    elif mode == "ebpf":
        before = bpf_prog_ids()
        env = dict(os.environ, BPFTRACE_MAX_MAP_KEYS="65536")
        bt = subprocess.Popen(["bpftrace", "-f", "json", os.path.join(col.HERE, "kernel_probes.bt")],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
        mapper = col.TidMapper()
        maps, ids, start_stats, t_start = {}, None, None, None
        try:
            for line in bt.stdout:
                if not line.startswith("{"):
                    continue
                msg = json.loads(line)
                if msg.get("type") == "map":
                    maps.update(msg["data"])
                    continue
                if not (msg.get("type") == "printf" and "TICK" in msg.get("data", "")):
                    continue
                # The first tick marks the start of the measured window: probes are attached by then.
                if ids is None:
                    ids = bpf_prog_ids() - before
                    start_stats = bpf_prog_stats(ids)
                    t_start = time.time()
                    u0, bt0 = usage(), proc_cpu(bt.pid)
                else:
                    col.ebpf_by_pod(maps, mapper, 5.0)  # the collector's per-tick userspace work
                maps = {}
                if t_start and time.time() - t_start >= secs:
                    break
            u1, bt1 = usage(), proc_cpu(bt.pid)
            end_stats = bpf_prog_stats(ids)
            res["window_s"] = time.time() - t_start
            res["bpf_progs"] = len(ids)
            res["bpf_run_ns"] = end_stats[0] - start_stats[0]
            res["bpf_run_cnt"] = end_stats[1] - start_stats[1]
        finally:
            bt.terminate()
            bt.wait(timeout=10)
        # Measured window only: bpftrace's own CPU (read from /proc while it runs, so its compile
        # and attach phase is excluded) plus this process's map parsing and thread mapping.
        res["user_s"] = (u1[0] - u0[0]) + (bt1[0] - bt0[0])
        res["sys_s"] = (u1[1] - u0[1]) + (bt1[1] - bt0[1])
        print(json.dumps(res))
        return
    u1 = usage()
    res.update(user_s=u1[0] - u0[0], sys_s=u1[1] - u0[1], window_s=secs)
    print(json.dumps(res))


if __name__ == "__main__":
    main()
