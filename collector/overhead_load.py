#!/usr/bin/env python3
"""Runs ONE telemetry source on its own, exactly as the collector does, and reports what it cost.

Modes (all poll every Online Boutique pod, the same way collector.py does):
  none      nothing (idle baseline)
  counters  every 5 s: cpu.stat, PSI (cpu/memory/io), memory.current, /proc/<pid>/net/dev and net/snmp
  ss5       every 5 s: `nsenter ... ss -tinH` in each pod's network namespace
  ss1       every 1 s: the same, as the 1 s polling arm does
  ebpf      bpftrace kernel_probes.bt, with the collector's map parsing and thread-to-pod mapping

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
