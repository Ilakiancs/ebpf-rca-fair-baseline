#!/usr/bin/env python3
"""Checks the blame probe against raw scheduler events recorded by perf (results-aws-culprit/, gate 1).

Three synthetic cases run at once, each in its own cgroups on its own pair of CPUs, with a victim of three
threads. perf records every sched_switch, wake-up and migration on the machine; this script works
out from those events alone who ran during each wait of the victim's threads and compares it with what
blame.bpf.c counted, for all waits and for waits longer than 1 ms. No pod is touched.

Usage (root, needs 6 CPUs and perf): validate_blame.py [seconds=15] [--json FILE]
"""
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
B = os.path.join(HERE, "build")
ROOT = "/sys/fs/cgroup/blame_check"
# name: (CPUs, {group: (cpu.weight, threads, on_us, off_us)})
VICTIM = (100, 3, 1000, 4000)
CASES = {
    "burst": ("0-1", {"victim": VICTIM, "culprit": (100, 2, 5000, 15000)}),
    "low_priority": ("2-3", {"victim": VICTIM, "culprit": (100, 2, 5000, 15000), "innocent": (1, 2, 1000, 0)}),
    "short_slices": ("4-5", {"victim": VICTIM, "culprit": (100, 2, 5000, 15000), "innocent": (100, 2, 200, 100)}),
}
SLOT = {"victim": 2, "culprit": 3, "innocent": 4}
THR = {"all": 0, "slow": 1_000_000}


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


def cleanup():
    for case in CASES:
        for g in SLOT:
            d = f"{ROOT}/{case}/{g}"
            if os.path.isdir(d):
                write(d + "/cgroup.kill", "1")
                for _ in range(50):
                    try:
                        os.rmdir(d)
                        break
                    except OSError:
                        time.sleep(0.05)
        if os.path.isdir(f"{ROOT}/{case}"):
            os.rmdir(f"{ROOT}/{case}")
    if os.path.isdir(ROOT):
        os.rmdir(ROOT)


def from_events(lines, group):
    """group: tid -> (case, slot name). Returns {(case, slot name or 'other'/'idle'): [all_ns, slow_ns]}."""
    ev = re.compile(r"\[(\d+)\]\s+(\d+)\.(\d+):\s+sched:(\w+):\s+(.*)")
    running, ran = {}, {}  # cpu -> (tid, since); cpu -> [(start, end, tid)], pruned as waits close
    waits, out = {}, {}    # tid -> [start, cpu, stretch start, [(ns, tid)]]
    n = 0

    def stretch(w, now):
        for s, e, tid in ran.get(w[1], []):
            d = min(e, now) - max(s, w[2])
            if d > 0:
                w[3].append((d, tid))
        if w[1] in running:
            tid, since = running[w[1]]
            d = now - max(since, w[2])
            if d > 0:
                w[3].append((d, tid))

    for line in lines:
        m = ev.search(line)
        if not m:
            continue
        cpu, now, name, rest = int(m[1]), int(m[2]) * 10**9 + int(m[3]), m[4], m[5]
        if name == "sched_switch":
            a = re.search(r"prev_pid=(\d+) prev_prio=\d+ prev_state=(\S+) ==> .*next_pid=(\d+)", rest)
            if not a:  # the short form: comm:pid [prio] STATE ==> comm:pid [prio]
                a = re.search(r":(\d+) \[\d+\] (\S+) ==> .*:(\d+) \[\d+\]", rest)
            prev, state, nxt = int(a[1]), a[2], int(a[3])
            if cpu in running:
                q = ran.setdefault(cpu, [])
                q.append((running[cpu][1], now, running[cpu][0]))
                if len(q) > 4000:
                    del q[:2000]
            del_run = running.pop(cpu, None)
            if nxt in waits:
                w = waits.pop(nxt)
                if w[1] == cpu and del_run:
                    stretch(w, now)
                n += 1
                length = now - w[0]
                case = group[nxt][0]
                for d, tid in w[3]:
                    c = group.get(tid)
                    who = "idle" if tid == 0 else c[1] if c and c[0] == case else "other"
                    t = out.setdefault((case, who), [0, 0])
                    t[0] += d
                    t[1] += d if length > THR["slow"] else 0
            running[cpu] = (nxt, now)
            if state.startswith("R") and group.get(prev, ("", ""))[1] == "victim":
                waits[prev] = [now, cpu, now, []]
        elif name in ("sched_wakeup", "sched_wakeup_new"):
            a = re.search(r"pid=(\d+).*target_cpu=(\d+)", rest) or re.search(r":(\d+) \[\d+\].*CPU:(\d+)", rest)
            tid, target = int(a[1]), int(a[2])
            if group.get(tid, ("", ""))[1] == "victim" and tid not in waits \
                    and all(r[0] != tid for r in running.values()):
                waits[tid] = [now, target, now, []]
        elif name == "sched_migrate_task":
            a = re.search(r"pid=(\d+).*dest_cpu=(\d+)", rest) or re.search(r":(\d+) \[\d+\] CPU:\d+ ==> CPU:(\d+)", rest)
            w = waits.get(int(a[1]))
            if w:
                stretch(w, now)
                w[1], w[2] = int(a[2]), now
    return out, n


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    secs = float(args[0]) if args else 15
    cleanup()
    tmp = tempfile.mkdtemp(prefix="blame_check")
    procs, probes, group = [], {}, {}
    try:
        os.mkdir(ROOT)
        write(ROOT + "/cgroup.subtree_control", "+cpu +cpuset")
        for case, (cpus, groups) in CASES.items():
            os.mkdir(f"{ROOT}/{case}")
            write(f"{ROOT}/{case}/cpuset.cpus", cpus)
            write(f"{ROOT}/{case}/cgroup.subtree_control", "+cpu +cpuset")
            ids = []
            for g, (weight, *_rest) in groups.items():
                d = f"{ROOT}/{case}/{g}"
                os.mkdir(d)
                write(d + "/cpu.weight", str(weight))
                ids.append(f"{os.stat(d).st_ino}:{SLOT[g]}")
                p = subprocess.Popen([f"{B}/burn", f"{tmp}/{case}_{g}"])
                write(d + "/cgroup.procs", str(p.pid))
                procs.append(p)
            probes[case] = subprocess.Popen([f"{B}/blame", "1", str(SLOT["victim"]), *ids],
                                            stdout=open(f"{tmp}/{case}.blame", "w"))
        time.sleep(1.5)
        perf = subprocess.Popen(["perf", "record", "-q", "-a", "-k", "CLOCK_MONOTONIC", "-m", "4M", "-o", f"{tmp}/perf.data",
                                 *[x for e in ("switch", "wakeup", "wakeup_new", "migrate_task")
                                   for x in ("-e", f"sched:sched_{e}")]], stderr=subprocess.PIPE, text=True)
        time.sleep(1.5)
        start = time.time() + 1
        for case, (_, groups) in CASES.items():
            for g, (_w, n, on, off) in groups.items():
                write(f"{tmp}/{case}_{g}.new", f"{n} {on} {off} {start} {start + secs}\n")
                os.rename(f"{tmp}/{case}_{g}.new", f"{tmp}/{case}_{g}")
        time.sleep(1 + secs / 2)
        for case, (_, groups) in CASES.items():
            for g in groups:
                with open(f"{ROOT}/{case}/{g}/cgroup.threads") as f:
                    group.update({int(t): (case, g) for t in f})
        time.sleep(secs / 2 + 1)
        for p in probes.values():
            p.send_signal(signal.SIGTERM)
        perf.send_signal(signal.SIGINT)
        err = perf.communicate()[1]
        for p in probes.values():
            p.wait()
        if "lost" in err.lower():
            print("perf:", err.strip())
    finally:
        for p in procs + list(probes.values()):
            p.poll() is None and p.kill()
        for p in procs:
            p.wait()
        cleanup()
    script = subprocess.Popen(["perf", "script", "-i", f"{tmp}/perf.data", "--ns", "-F", "tid,cpu,time,event,trace"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    ref, n = from_events(script.stdout, group)
    print(f"{secs:.0f} s, {n} waits of the victims in the perf recording\n")
    print(f"{'case':<13}{'slot':<10}{'waits':<6}{'blame ms':>10}{'perf ms':>10}{'diff':>8}")
    rows, worst = [], 0
    for case, (_, groups) in CASES.items():
        with open(f"{tmp}/{case}.blame") as f:
            last = [json.loads(line) for line in f if line.startswith('{"t"')][-1]
        total = sum(v[0] for (c, _), v in ref.items() if c == case) / 1e6
        for g in [*groups, "other", "idle"]:
            slot = SLOT.get(g, 1 if g == "idle" else 0)
            got = last["blame"].get(str(slot), [0] * 5)
            for kind, i, j in (("all", 0, 0), ("slow", 2, 1)):
                a, b = got[i] / 1e3, ref.get((case, g), [0, 0])[j] / 1e6
                diff = (a - b) / b if b else 0.0
                counts = b > 0.02 * total  # tiny shares are noise
                worst = max(worst, abs(diff) if counts else 0)
                rows.append({"case": case, "slot": g, "waits": kind, "blame_ms": a, "perf_ms": b})
                print(f"{case:<13}{g:<10}{kind:<6}{a:>10.1f}{b:>10.1f}{diff:>8.1%}{'' if counts else '  (small)'}")
        w = last["waits"]
        print(f"{'':<13}{w[0]} waits, {w[1]} moved CPU while waiting, {w[3]} not chargeable; "
              f"probe CPU {last['cost'][0]:.0f} ms\n")
    print(f"largest difference among shares above 2%: {worst:.1%} -> {'PASS' if worst <= 0.05 else 'FAIL'} (limit 5%)")
    if "--json" in sys.argv:
        with open(sys.argv[sys.argv.index("--json") + 1], "w") as f:
            json.dump({"seconds": secs, "waits": n, "worst": worst, "rows": rows}, f, indent=1)
    subprocess.run(["rm", "-rf", tmp])
    sys.exit(worst > 0.05)


if __name__ == "__main__":
    main()
