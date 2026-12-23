#!/usr/bin/env python3
"""Runs the action study (results-aws-action/) on a one-node k3s cluster with Online Boutique.

  run_action.py setup                deploy the candidate pods and the latency probe
  run_action.py calibrate            find the sleep times that give each load its CPU use, write loads.json
  run_action.py smoke [options]      gate runs, one per victim; these never compare the two pods
  run_action.py run [options]        the study; run it again to resume or to redo invalid runs
  run_action.py reset | teardown     undo what a killed run left behind | remove the pods

Run as root, after `make -C collector/core culprit` and scripts/deploy-app.sh. Two pods share a CPU with the
victim: "burst" runs 5 ms at a time, "short" runs in short slices. After a baseline and a contention window,
every action is taken once per block, in random order. Each run gets a folder with label.json, blame.jsonl
(eBPF) and threads.jsonl (no eBPF); analysis/action.py reads them. Cluster handling comes from run_culprit.py.
"""
import argparse
import json
import os
import random
import signal
import subprocess
import sys
import time

import run_culprit as rc

VICTIMS = {**rc.VICTIMS, "adservice": 9555, "checkoutservice": 5050, "paymentservice": 50051, "shippingservice": 50051}
BURST_ON = 5000  # us of CPU time
# setting: sleep of the burst pod (us), slice of the short pod (us), CPU use of the short pod (cores)
SETTINGS = {f"b{b // 1000}-s{s}-u{round(u * 100)}": (b, s, u)
            for b in (15000, 35000) for s in (200, 1000) for u in (0.32, 0.20)}
MAIN = "b15-s200-u32"  # the pilot's scenario D
ACTIONS = ["none", "freeze_burst", "freeze_short", "halve_burst", "halve_short"]
# Gate runs measure no latency while a single pod is acted on, so that they cannot hint at the study's answer.
SMOKE = ["none", "none_grouped", "freeze_both", "halve_burst", "halve_short"]
UNMEASURED = {"halve_burst", "halve_short"}
# fortio starts its 8 connections together, so by default requests come in groups of 8. -uniform spaces the
# connections evenly, -jitter moves each request by up to 10% of its wait.
SPREAD, GROUPED = ["-uniform", "-jitter"], []


class Latency(rc.Latency):
    def __init__(self, ip, port, secs, qps, timing):
        self.t0 = time.time()
        self.p = subprocess.Popen(
            [*rc.KUBECTL, "exec", "probe", "--", "fortio", "load", "-quiet", "-grpc", "-healthservice", "", *timing,
             "-qps", str(qps), "-c", "8", "-t", f"{secs}s", "-r", "0.00005", "-p", "50,90,95,99", "-json", "-", f"{ip}:{port}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


class Node:
    """Cgroups of all pods, with the victim and the candidates placed on the shared CPU."""

    def __init__(self, layout, victim):
        rc.reset()
        rc.sh([*rc.KUBECTL, "wait", "--for=condition=Ready", "pod", "--all", "--timeout=300s"])
        items = {p["metadata"]["uid"]: p for p in rc.pods_json()}
        cgs = rc.col.find_pod_cgroups()
        self.dir = {items[u]["metadata"]["labels"].get("app", ""): d for u, d in cgs.items() if u in items}
        ips = {p["metadata"]["labels"].get("app", ""): p["status"]["podIP"] for p in items.values()}
        self.victim, self.address = victim, (ips[victim], VICTIMS[victim])
        self.candidates = [*rc.BURSTABLE, rc.BEST_EFFORT]
        for pod in [victim, *self.candidates]:
            rc.write(self.dir[pod] + "/cpuset.cpus", rc.cpus(layout, "pool"))
        rc.write(self.dir["probe"] + "/cpuset.cpus", rc.cpus(layout, "control"))

    def usage(self, pod):
        """CPU time so far, s."""
        return rc.col.read_kv(self.dir[pod] + "/cpu.stat")["usage_usec"] / 1e6

    def freeze(self, pod, on):
        rc.write(self.dir[pod] + "/cgroup.freeze", "1" if on else "0")

    def frozen(self, pod):
        return "frozen 1" in rc.read(self.dir[pod] + "/cgroup.events")

    def cap(self, pod, cores):
        """Limit a pod's CPU; None lifts the limit. quota.json lets reset() undo it after a crash."""
        path, note = self.dir[pod] + "/cpu.max", f"{rc.CTL}/quota.json"
        if cores is None:
            rc.write(path, json.loads(rc.read(note))[path])
            os.unlink(note)
        else:
            rc.write(note, json.dumps({path: rc.read(path)}))
            rc.write(path, f"{max(1000, int(cores * 100000))} 100000")


def start_load(pod, load, start, stop):
    rc.write(f"{rc.CTL}/.{pod}", f"{load} {start} {stop}\n")
    os.rename(f"{rc.CTL}/.{pod}", f"{rc.CTL}/{pod}")


def one_run(args, layout, loads, setting, victim, rep, out):
    burst_off, slice_us, target = SETTINGS[setting]
    rng = random.Random(f"{args.seed}/{setting}/{victim}/{rep}")
    pods = dict(zip(("burst", "short"), rng.sample(rc.BURSTABLE, 2)))
    actions = SMOKE if args.command == "smoke" else ACTIONS
    blocks = [rng.sample(actions, len(actions)) for _ in range(args.blocks)]
    load = {"burst": f"1 {BURST_ON} {burst_off}", "short": f"1 {slice_us} {loads[setting]}"}

    node = Node(layout, victim)
    before = rc.app_restarts()
    vdir = node.dir[victim]
    busy = args.contention + args.blocks * len(actions) * (args.hold + args.between) + 30
    warmer = rc.start_warmer(layout, time.time() + args.baseline + busy + 30)
    slots = {2: victim, **dict(enumerate([a for a in node.dir if a != victim], 3))}
    slots[len(slots) + 2] = "warmer"
    where = {s: rc.WARM if a == "warmer" else node.dir[a] for s, a in slots.items()}
    prio = {a: rc.priority(where[s], vdir) for s, a in slots.items() if a not in (victim, "warmer")}

    d = os.path.join(out, f"{time.strftime('%Y%m%d-%H%M%S')}_{setting}_{victim}_r{rep}")
    os.makedirs(d)
    reasons, phases, procs, use, t_base, start, diag_end = [], [], [], {}, None, None, None
    try:
        for tool, cmd in (("blame", ["1", "2", *[f"{i}:{s}" for s, w in where.items() for i in rc.tree_ids(w)]]),
                          ("threads", ["10", "2", *[f"{s}:{w}" for s, w in where.items()]])):
            with open(f"{d}/{tool}.jsonl", "w") as f, open(f"{d}/{tool}.err", "w") as e:
                procs.append(subprocess.Popen(["taskset", "-c", rc.cpus(layout, "control"), f"{rc.BUILD}/{tool}", *cmd],
                                              stdout=f, stderr=e))
        for tool in ("blame", "threads"):
            for _ in range(100):
                if "ready" in rc.read(f"{d}/{tool}.jsonl")[:40]:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError(f"{tool} did not start: " + rc.read(f"{d}/{tool}.err"))

        def measure(action, end, block=None, timing=SPREAD, latency=True):
            """Record CPU use, and latency if wanted, from now to shortly before `end`."""
            t0, u0 = time.time(), {p: node.usage(p) for p in [victim, *node.candidates]}
            secs = int(end - t0 - 1.5)
            row = Latency(*node.address, secs, args.qps, timing).result() if latency else {}
            time.sleep(max(0, end - time.time()))
            t1 = time.time()
            if latency and ("error" in row or row["failed"] > 0.01 * row["n"]):
                reasons.append(f"latency probe failed in {action}")
            if t1 > end + 1:
                reasons.append(f"{action} ran {t1 - end:.1f} s late")
            cores = {p: (node.usage(p) - u) / (t1 - t0) for p, u in u0.items()}
            phases.append({"phase": action, "block": block, "t0": t0, "t1": t1, "cores": cores, **row})
            return cores

        t_base = time.time()
        idle = measure("baseline", t_base + args.baseline)
        reasons += [f"{p} was busy in the baseline" for p in node.candidates if idle[p] > 0.02]

        start = time.time() + 0.5
        for role, pod in pods.items():
            start_load(pod, load[role], start, start + busy)
        time.sleep(max(0, start - time.time()))
        cores = measure("contention", start + args.contention)
        use = {role: cores[pod] for role, pod in pods.items()}
        diag_end = time.time()

        for b, order in enumerate(blocks, 1):
            for action in order:
                t = time.time()
                kind, _, who = action.partition("_")
                held = [] if kind == "none" else list(pods.values()) if who == "both" else [pods[who]]
                for pod in held:
                    node.freeze(pod, True) if kind == "freeze" else node.cap(pod, use[who] / 2)
                time.sleep(1)
                if kind == "freeze" and not all(node.frozen(p) for p in held):
                    reasons.append(f"{action} did not take hold")
                measure(action, t + args.hold, b, GROUPED if who == "grouped" else SPREAD,
                        not (args.command == "smoke" and action in UNMEASURED))
                for pod in held:
                    node.freeze(pod, False) if kind == "freeze" else node.cap(pod, None)
                time.sleep(args.between)
        if rc.read(vdir + "/cpuset.cpus") != rc.col_format(layout["pool"]):
            reasons.append("the victim's cpuset was changed during the run")
        if warmer.poll() is not None or any(p.poll() is not None for p in procs):
            reasons.append("a helper process died")
    except BaseException:
        reasons.append("interrupted")
        raise
    finally:
        for p in procs:
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
        for p in procs:
            p.wait()
        rc.reset()
        warmer.wait()
        if "interrupted" not in reasons and rc.app_restarts() != before:
            reasons.append("a container restarted")
        rc.write(f"{d}/label.json", json.dumps({
            "study": "action", "smoke": args.command == "smoke", "registered": os.path.exists(f"{out}/PREREG.md"),
            "setting": setting, "victim": victim, "repeat": rep, **pods, "target": target, "loads": load, "blocks": blocks,
            "t_baseline": t_base, "t_inject": start, "t_diag_end": diag_end, "slots": slots, "priority": prio,
            "contention_cores": use, "layout": layout, "phases": phases, "kernel": os.uname().release,
            "machine": os.uname().machine, "settings": {k: v for k, v in vars(args).items() if k != "command"},
            "valid": not reasons, "invalid_reason": "; ".join(reasons)}, indent=1))
    return reasons


def calibrate(args):
    """Sleep of the short pod per setting, from its CPU use alone; the latency of these runs is thrown away."""
    layout, found = rc.cpu_layout(), {}

    def used(node, setting, off, secs=10):
        burst_off, slice_us, _ = SETTINGS[setting]
        start = time.time() + 0.5
        start_load("cand-1", f"1 {BURST_ON} {burst_off}", start, start + secs + 60)
        start_load("cand-2", f"1 {slice_us} {off}", start, start + secs + 60)
        time.sleep(1.5)
        t0, u0 = time.time(), node.usage("cand-2")
        Latency(*node.address, secs - 2, args.qps, SPREAD).result()
        cores = (node.usage("cand-2") - u0) / (time.time() - t0)
        for pod in ("cand-1", "cand-2"):
            os.unlink(f"{rc.CTL}/{pod}")
        time.sleep(0.5)
        return cores

    worst = 0
    try:
        for step, victim in (("tune", "recommendationservice"), ("check", "cartservice")):
            node = Node(layout, victim)
            warmer = rc.start_warmer(layout, time.time() + 1800)
            for name, (_, on, target) in SETTINGS.items():
                off = found.get(name, on / target - on)
                for _ in range(3 if step == "tune" else 0):
                    off = max(1, off + on / target - on / used(node, name, round(off)))
                found[name] = round(off)
                if step == "check":
                    got = used(node, name, found[name])
                    worst = max(worst, abs(got / target - 1))
                    print(f"{name}: sleep {found[name]} us, CPU use {got:.3f}, target {target} ({got / target - 1:+.1%})", flush=True)
            rc.reset()
            warmer.wait()
    finally:
        rc.reset()
    if worst > 0.1:
        sys.exit("a load is more than 10% off its target: nothing written")
    rc.write(args.loads, json.dumps(found, indent=1) + "\n")
    print("wrote", args.loads)


def matrix(args):
    if args.command == "smoke":
        plan = [(MAIN, v, 1) for v in args.victims.split(",")]
    else:
        plan = [(s, v, r) for s in args.settings.split(",") for v in args.victims.split(",") for r in ((1, 2) if s == MAIN else (1,))]
    random.Random(args.seed).shuffle(plan)
    return plan


def run(args):
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    if not os.path.exists(args.loads):
        sys.exit(f"{args.loads} is missing: run `calibrate` first")
    loads, layout, plan, bad = json.loads(rc.read(args.loads)), rc.cpu_layout(), matrix(args), 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    rc.sh(["sysctl", "-w", "kernel.bpf_stats_enabled=1"])
    try:
        for i, (s, v, r) in enumerate(plan, 1):
            tag = f"[{i}/{len(plan)}] {s} {v} r{r}:"
            if rc.done(out, s, v, r):
                print(tag, "already done", flush=True)
                continue
            t = time.time()
            reasons = one_run(args, layout, loads, s, v, r, out)
            bad += bool(reasons)
            print(tag, f"{time.time() - t:.0f} s", "INVALID: " + "; ".join(reasons) if reasons else "ok", flush=True)
            time.sleep(args.cooldown)
    finally:
        rc.reset()
        rc.sh(["sysctl", "-w", "kernel.bpf_stats_enabled=0"])
    print(f"done, {bad} invalid; run it again to redo those" if bad else "done")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["setup", "calibrate", "smoke", "run", "reset", "teardown"])
    ap.add_argument("--out", help="default: results-aws-action, or results-smoke/action for gate runs")
    ap.add_argument("--loads", default=os.path.join(rc.ROOT, "results-aws-action", "loads.json"))
    ap.add_argument("--victims", default=",".join(VICTIMS))
    ap.add_argument("--settings", default=",".join(SETTINGS))
    ap.add_argument("--seed", type=int, default=20261223)
    ap.add_argument("--qps", type=int, default=100)
    ap.add_argument("--baseline", type=int, default=20)
    ap.add_argument("--contention", type=int, default=45)
    ap.add_argument("--blocks", type=int, default=3)
    ap.add_argument("--hold", type=int, default=20, help="seconds each action is held")
    ap.add_argument("--between", type=int, default=4)
    ap.add_argument("--cooldown", type=int, default=10)
    args = ap.parse_args()
    args.out = args.out or os.path.join(rc.ROOT, *(["results-smoke", "action"] if args.command == "smoke" else ["results-aws-action"]))
    if args.command in ("smoke", "run"):
        run(args)
    else:
        {"setup": rc.setup, "calibrate": lambda: calibrate(args), "reset": rc.reset, "teardown": rc.teardown}[args.command]()


if __name__ == "__main__":
    main()
