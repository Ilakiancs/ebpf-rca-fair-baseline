#!/usr/bin/env python3
"""Runs the action study (results-aws-action/) on a one-node k3s cluster with Online Boutique.

  run_action.py setup                deploy the candidate pods and the latency probe
  run_action.py calibrate            find the sleep times that give each load its CPU use, write loads.json
  run_action.py smoke [options]      gate runs, one per victim; these never compare the two pods
  run_action.py run --deployment N   one part of the study (N is 1 to 4, each on its own fresh node); run it again to resume
  run_action.py rehearse [options]   the same with any timing, to test the code; the analysis never accepts these runs
  run_action.py reset | teardown     undo what a killed run left behind | remove the pods

Run as root, after `make -C collector/core culprit` and scripts/deploy-app.sh. Two pods share a CPU with the
victim: "burst" runs 5 ms at a time, "short" runs in short slices. After a baseline and a contention window,
every action is taken once per block, in random order; every second run of the main setting reverses the one before. Each run gets a
folder with label.json, blame.jsonl (eBPF) and threads.jsonl (no eBPF); analysis/action.py reads them. Cluster handling comes
from run_culprit.py. Nothing is ever deleted or overwritten: failed runs keep their folder, and journal-N.jsonl logs every step.

When something fails: a run that goes wrong is kept, counts as one of 3 attempts, and is repeated after the others. A run stopped from
outside (signal, reboot) does not count. If the cluster does not answer for 5 minutes, or 3 runs in a row fail, the runner stops.
"""
import argparse
import fcntl
import hashlib
import json
import os
import random
import signal
import subprocess
import sys
import threading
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
ATTEMPTS = 3  # failed runs allowed per cell of the plan before it is given up
IN_A_ROW = 3  # failed runs in a row, of any cell, after which the node itself is suspect
MAIN_RUNS = 4  # per victim, each on its own node; every other setting is run once
DEPLOYMENTS = 4
GAP = 5  # seconds that may be missing in a collector's data; at most 1.01 in the 132 earlier runs on AWS
PATIENCE, HANG = 300, 60  # seconds to wait for a cluster that does not answer, and for a single call
# Study runs use exactly these; analysis/action.py checks them again.
PROTOCOL = dict(seed=20261223, qps=100, baseline=20, contention=45, blocks=3, hold=20, between=4, cooldown=10, warm=60, warm_all=600)
RULES = ["PREREG.md", "AMENDMENT-1.md", "loads.json"]


def write(path, text):
    """Whole or not at all, also after a power cut."""
    with open(path + ".part", "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".part", path)


def read_label(d):
    """The label of a run, or None if it has none that can be read: the run was cut off."""
    try:
        return json.loads(rc.read(f"{d}/label.json"))
    except (OSError, ValueError):
        return None


def holes(path, t0, t1):
    """Does a collector's file lack anything between t0 and t1? It writes a row every second."""
    times = [t0]
    with open(path) as f:
        for line in f:
            if line.startswith('{"t"') and line.endswith("}\n"):  # as the analysis reads it
                try:
                    times.append(max(times[-1], json.loads(line)["t"]))
                except ValueError:  # two lines cut off by a full disk and joined
                    pass
    return max(b - a for a, b in zip(times, [*times[1:], t1])) > GAP


def digest(text):
    return hashlib.sha256(text if isinstance(text, bytes) else text.encode()).hexdigest()[:16]


def file_digest(path):
    with open(path, "rb") as f:
        return digest(f.read())


def node_id():
    """Tells nodes apart without publishing their real id."""
    return digest("action study " + rc.read("/etc/machine-id"))


def kubectl(*args, patience=None):
    """Repeats a failed or hanging call until it works or patience runs out."""
    stop = time.time() + (PATIENCE if patience is None else patience)
    while True:
        try:
            return rc.sh([*rc.KUBECTL, *args], timeout=HANG)
        except (subprocess.SubprocessError, OSError) as e:
            if time.time() > stop:
                raise RuntimeError(f"kubectl {args[0]} failed: {(getattr(e, 'stderr', '') or str(e))[-200:]}") from e
            time.sleep(3)


def pods():
    return json.loads(kubectl("get", "pods", "-o", "json"))["items"]


def restarts():
    """As rc.app_restarts(), but patient."""
    return sorted((p["metadata"]["labels"].get("app", ""), p["metadata"]["uid"],
                   sum(c["restartCount"] for c in p["status"].get("containerStatuses", []))) for p in pods())


class Stop:
    """A signal ends the runner, but never while a run is being closed and its label written."""
    hold = asked = False

    @classmethod
    def signal(cls, *_):
        cls.asked = True
        if not cls.hold:
            sys.exit(1)


class Journal:
    """One line per event, only ever added to."""

    def __init__(self, path):
        self.path = path

    def __call__(self, event, **what):
        with open(self.path, "a") as f:
            f.write(json.dumps({"at": time.strftime("%FT%TZ", time.gmtime()), "event": event, **what}) + "\n")
            f.flush()
            os.fsync(f.fileno())


class Latency(rc.Latency):
    def __init__(self, ip, port, secs, qps, timing):
        self.t0, self.secs = time.time(), secs
        self.p = subprocess.Popen(
            [*rc.KUBECTL, "exec", "probe", "--", "fortio", "load", "-quiet", "-grpc", "-healthservice", "", *timing,
             "-qps", str(qps), "-c", "8", "-t", f"{secs}s", "-r", "0.00005", "-p", "50,90,95,99", "-json", "-", f"{ip}:{port}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def result(self):
        killer = threading.Timer(self.secs + HANG / 2, self.p.kill)  # a hanging kubectl must not hang the study
        killer.start()
        try:
            return super().result()
        finally:
            killer.cancel()


class Node:
    """Cgroups of all pods, with the victim and the candidates placed on the shared CPU."""

    def __init__(self, layout, victim):
        rc.reset()
        kubectl("wait", "--for=condition=Ready", "pod", "--all", "--timeout=50s")
        items = {p["metadata"]["uid"]: p for p in pods()}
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


def ready(layout, victim):
    """A node with every pod in place. Pods may be replaced while we look, so look again for a while."""
    stop = time.time() + PATIENCE
    while True:
        try:
            return Node(layout, victim)
        except (KeyError, OSError) as e:
            if time.time() > stop:
                raise RuntimeError(f"the pods are not in place: {type(e).__name__} {e}") from e
            time.sleep(3)


def start_load(pod, load, start, stop):
    rc.write(f"{rc.CTL}/.{pod}", f"{load} {start} {stop}\n")
    os.rename(f"{rc.CTL}/.{pod}", f"{rc.CTL}/{pod}")


def order(seed, setting, victim, rep, actions=ACTIONS, blocks=3):
    """The actions of each block. Runs 2 and 4 are runs 1 and 3 backwards, so that a steady drift within a run cancels over the pair."""
    rng = random.Random(f"{seed}/{setting}/{victim}/{(rep - 1) // 2 * 2 + 1}")
    rng.sample(rc.BURSTABLE, 2)  # the draw of the pods, made in one_run
    out = [rng.sample(actions, len(actions)) for _ in range(blocks)]
    return [b[::-1] for b in out[::-1]] if rep % 2 == 0 else out


def warm_up(addresses, secs, qps):
    """Spread requests to every address at once, so that services which speed up with use have done so. Not measured."""
    return [p.result() for p in [Latency(ip, port, secs, qps, SPREAD) for ip, port in addresses]]


def one_run(args, layout, loads, setting, victim, rep, out):
    burst_off, slice_us, target = SETTINGS[setting]
    rng = random.Random(f"{args.seed}/{setting}/{victim}/{rep}")
    pods_of = dict(zip(("burst", "short"), rng.sample(rc.BURSTABLE, 2)))
    actions = SMOKE if args.command == "smoke" else ACTIONS
    blocks = order(args.seed, setting, victim, rep, actions, args.blocks)
    load = {"burst": f"1 {BURST_ON} {burst_off}", "short": f"1 {slice_us} {loads[setting]}"}

    node = ready(layout, victim)
    d = os.path.join(out, f"{time.strftime('%Y%m%d-%H%M%S')}_{setting}_{victim}_r{rep}")
    os.makedirs(d)
    reasons, phases, procs, warm, use, slots, prio = [], [], [], [], {}, {}, {}
    warmer = before = t_base = start = diag_end = None
    stopped = False
    try:
        warm = warm_up([node.address], args.warm, args.qps) if args.warm else []
        if any("error" in w or w["failed"] > 0.01 * w["n"] for w in warm):
            raise RuntimeError("the warm-up of the victim failed")
        before = restarts()
        vdir = node.dir[victim]
        busy = args.contention + args.blocks * len(actions) * (args.hold + args.between) + 30
        slots = {2: victim, **dict(enumerate([a for a in node.dir if a != victim], 3))}
        slots[len(slots) + 2] = "warmer"
        where = {s: rc.WARM if a == "warmer" else node.dir[a] for s, a in slots.items()}
        warmer = rc.start_warmer(layout, time.time() + args.baseline + busy + 30)
        prio = {a: rc.priority(where[s], vdir) for s, a in slots.items() if a not in (victim, "warmer")}
        for tool, cmd in (("blame", ["1", "2", *[f"{i}:{s}" for s, w in where.items() for i in rc.tree_ids(w)]]),
                          ("threads", ["10", "2", *[f"{s}:{w}" for s, w in where.items()]])):
            with open(f"{d}/{tool}.jsonl", "w") as f, open(f"{d}/{tool}.err", "w") as e:
                # pdeathsig: if the runner is killed, its collectors must not live on and disturb the next run
                procs.append(subprocess.Popen(["setpriv", "--pdeathsig", "KILL", "taskset", "-c", rc.cpus(layout, "control"), f"{rc.BUILD}/{tool}", *cmd],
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
        for role, pod in pods_of.items():
            start_load(pod, load[role], start, start + busy)
        time.sleep(max(0, start - time.time()))
        cores = measure("contention", start + args.contention)
        use = {role: cores[pod] for role, pod in pods_of.items()}
        diag_end = time.time()

        for b, actions_now in enumerate(blocks, 1):
            for action in actions_now:
                t = time.time()
                kind, _, who = action.partition("_")
                held = [] if kind == "none" else list(pods_of.values()) if who == "both" else [pods_of[who]]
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
    except Exception as e:  # something broke: this counts as an attempt, and the study goes on
        reasons.append(f"error: {type(e).__name__}: {str(e)[-300:]}")
    except BaseException:  # stopped from outside: does not count
        stopped = True
        reasons.append("interrupted")
        raise
    finally:
        Stop.hold = True

        def step(what, f):
            """Whatever goes wrong while cleaning up, the label must still be written."""
            try:
                return f()
            except Exception as e:
                reasons.append(f"{what} failed: {type(e).__name__}: {str(e)[-300:]}")

        def collectors():
            for p in procs:
                if p.poll() is None:
                    p.send_signal(signal.SIGTERM)
            for p in procs:
                try:
                    p.wait(30)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
                    raise
        step("stopping the collectors", collectors)
        for tool in ("blame", "threads") if phases else ():
            if step(f"reading the data of {tool}", lambda: holes(f"{d}/{tool}.jsonl", phases[0]["t0"], phases[-1]["t1"])):
                reasons.append(f"the data of {tool} have a hole")
        step("clean-up", rc.reset)
        step("stopping the warmer", lambda: warmer and warmer.wait(30))
        if before and not stopped and step("the check for restarts", restarts) not in (before, None):
            reasons.append("a container restarted")
        os.sync()  # the data must be on disk before a label calls them valid
        write(f"{d}/label.json", json.dumps({
            "study": "action", "smoke": args.command == "smoke", "rehearsal": args.command == "rehearse", "rules": args.rules,
            "code": {f: file_digest(os.path.join(rc.ROOT, "scripts", f)) for f in ("run_action.py", "run_culprit.py")},
            "node": node_id(), "deployment": args.deployment, "warm_up": warm,
            "setting": setting, "victim": victim, "repeat": rep, **pods_of, "target": target, "loads": load, "blocks": blocks,
            "t_baseline": t_base, "t_inject": start, "t_diag_end": diag_end, "slots": slots, "priority": prio,
            "contention_cores": use, "layout": layout, "phases": phases, "kernel": os.uname().release,
            "machine": os.uname().machine, "settings": {k: v for k, v in vars(args).items() if k not in ("command", "rules")},
            "valid": not reasons, "interrupted": stopped, "invalid_reason": "; ".join(reasons)}, indent=1))
        Stop.hold = False
    if Stop.asked:
        sys.exit(1)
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


def assign(seed):
    """(setting, victim, repeat) -> deployment, 1 to 4. By design each deployment has one main run of every victim, two of each repeat 1 to 4,
    and two victims in every other setting. A setting and its opposite in all three factors run on the same deployment."""
    group = {v: i // 2 for i, v in enumerate(random.Random(f"{seed}/deployment").sample(sorted(VICTIMS), 8))}
    out = {}
    for s, (b, slice_us, u) in SETTINGS.items():
        b, sl, u = b == 35000, slice_us == 1000, u == 0.20
        for v in VICTIMS:
            if s == MAIN:
                out.update({(s, v, r): 1 + ((r - 1) ^ group[v]) for r in range(1, MAIN_RUNS + 1)})
            else:
                out[s, v, 1] = 1 + ((2 * (b ^ sl) + (sl ^ u)) ^ group[v])
    return out


def matrix(args):
    victims, settings = args.victims.split(","), args.settings.split(",")
    if args.command == "smoke":
        plan = [(MAIN, v, 1) for v in victims]
    else:
        plan = [c for c, d in assign(args.seed).items() if d == args.deployment and c[0] in settings and c[1] in victims]
    # another order on every node: a victim's main runs must not all come at the same time of the session
    random.Random(f"{args.seed}/order/{args.deployment}").shuffle(plan)
    return plan


def attempts(out, cell):
    """(has a valid run, failed runs) of a cell on this node. Runs stopped from outside or cut off do not count. A part must come from one
    machine: on a new node it starts again, and the runs of the lost one are kept but not used."""
    labels = [read_label(f"{out}/{n}") for n in os.listdir(out) if n.endswith("_{}_{}_r{}".format(*cell))]
    labels = [x for x in labels if x and x.get("node") == node_id()]
    return any(x["valid"] for x in labels), sum(not x["valid"] and not x.get("interrupted") for x in labels)


def rules(args, out):
    """Digests of the rules a study run is made under. Refuses to start if anything is not as registered."""
    if args.command != "run":
        return {}
    lack = [f for f in RULES if not os.path.exists(f"{out}/{f}")]
    if lack:
        sys.exit(f"missing in {out}: {', '.join(lack)}. Nothing runs unregistered")
    if not any(x.startswith("**Status: in force") for x in rc.read(f"{out}/AMENDMENT-1.md").splitlines()):
        sys.exit("AMENDMENT-1.md is not in force: its status line does not say so. Use `rehearse` to test the code")
    if os.path.realpath(args.loads) != os.path.realpath(f"{out}/loads.json"):
        sys.exit(f"study runs use the registered {out}/loads.json")
    other = [f"--{k.replace('_', '-')} {getattr(args, k)} instead of {v}" for k, v in PROTOCOL.items() if getattr(args, k) != v]
    other += [f"only some {k}" for k, v in (("victims", VICTIMS), ("settings", SETTINGS)) if sorted(getattr(args, k).split(",")) != sorted(v)]
    if other:
        sys.exit("not the registered protocol: " + "; ".join(other) + ". Use `rehearse` to test the code")
    return {f: file_digest(f"{out}/{f}") for f in RULES}


def check_node(args, out, journal):
    """Every part of the study needs a node of its own. If that is lost, the part starts again on a new one, which is noted, and never goes back."""
    here = node_id()
    labels = [x for x in (read_label(f"{out}/{n}") for n in sorted(os.listdir(out)) if os.path.isdir(f"{out}/{n}")) if x and x.get("study") == "action"]
    parts = {x["deployment"] for x in labels if x["node"] == here} - {args.deployment}
    if parts and args.command == "run":
        sys.exit(f"this node already ran part {min(parts)}: start part {args.deployment} on a fresh one")
    mine = [x["node"] for x in labels if x["deployment"] == args.deployment]  # by time, which the names begin with
    before = set(mine) - {here}
    if here in mine and mine[-1] != here:
        sys.exit(f"part {args.deployment} was started again on another node ({mine[-1]}): it goes on there")
    if before:
        print(f"note: part {args.deployment} began on another node ({', '.join(sorted(before))}); it starts again on this one, and those runs do not count", flush=True)
        journal("replaces", nodes=sorted(before))


def run(args):
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    if not os.path.exists(args.loads):
        sys.exit(f"{args.loads} is missing: run `calibrate` first")
    args.rules = rules(args, out)
    lock = open("/run/culprit.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("another runner is at work on this node")
    loads, layout, plan = json.loads(rc.read(args.loads)), rc.cpu_layout(), matrix(args)
    journal = Journal(f"{out}/journal-{args.deployment or args.command}.jsonl")
    check_node(args, out, journal)
    for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(s, Stop.signal)
    journal("start", command=args.command, node=node_id(), boot=digest(rc.read("/proc/sys/kernel/random/boot_id")), rules=args.rules, cells=len(plan))
    rc.sh(["sysctl", "-w", "kernel.bpf_stats_enabled=1"])
    in_a_row, how = 0, "stopped from outside"

    def left():
        """Cells still to run: all without a valid run that have attempts left. Failed ones come back after the others."""
        got = {c: attempts(out, c) for c in plan}
        return [c for c in plan if not got[c][0] and (args.command == "smoke" or got[c][1] < ATTEMPTS)]
    try:
        todo = left()
        print(f"{len(plan)} runs planned, {len(todo)} to do", flush=True)
        if args.warm_all and todo:
            rc.reset()
            ips = {p["metadata"]["labels"].get("app", ""): p["status"]["podIP"] for p in pods()}
            print(f"warming up all {len(VICTIMS)} services for {args.warm_all} s", flush=True)
            got = dict(zip(VICTIMS, warm_up([(ips[v], port) for v, port in VICTIMS.items()], args.warm_all, args.qps)))
            write(f"{out}/warm-up-{args.deployment}-{time.strftime('%Y%m%d-%H%M%S')}.json", json.dumps(got, indent=1) + "\n")
            if any("error" in w for w in got.values()):
                raise RuntimeError("no answer in the warm-up from " + ", ".join(v for v, w in got.items() if "error" in w))
        while todo:
            for i, (s, v, r) in enumerate(todo, 1):
                tag, t = f"[{i}/{len(todo)}] {s} {v} r{r}:", time.time()
                journal("run", setting=s, victim=v, repeat=r, attempt=attempts(out, (s, v, r))[1] + 1)
                reasons = one_run(args, layout, loads, s, v, r, out)
                journal("end", setting=s, victim=v, repeat=r, seconds=round(time.time() - t), valid=not reasons, reasons=reasons)
                print(tag, f"{time.time() - t:.0f} s", "INVALID: " + "; ".join(reasons) if reasons else "ok", flush=True)
                in_a_row = in_a_row + 1 if reasons else 0
                if in_a_row == IN_A_ROW:
                    raise RuntimeError(f"{IN_A_ROW} runs in a row failed: look at this node, then start again to go on")
                time.sleep(args.cooldown)
            todo = [] if args.command == "smoke" else left()
            if todo:
                print(f"{len(todo)} failed runs to repeat", flush=True)
        how = "complete"
    except Exception as e:
        how = f"{type(e).__name__}: {str(e)[-300:]}"
        sys.exit(f"stopped, {how}")
    finally:
        try:
            rc.reset()
            rc.sh(["sysctl", "-w", "kernel.bpf_stats_enabled=0"])
        finally:
            journal("stop", how=how)
    given_up = [c for c in plan if not attempts(out, c)[0]]
    print("done" + (f"; no valid run of {', '.join(' '.join(map(str, c)) for c in given_up)}" if given_up else ""))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["setup", "calibrate", "smoke", "run", "rehearse", "reset", "teardown"])
    ap.add_argument("--out", help="default: results-aws-action, or results-smoke/action for gate runs")
    ap.add_argument("--loads", default=os.path.join(rc.ROOT, "results-aws-action", "loads.json"))
    ap.add_argument("--victims", default=",".join(VICTIMS))
    ap.add_argument("--settings", default=",".join(SETTINGS))
    ap.add_argument("--seed", type=int, default=PROTOCOL["seed"])
    ap.add_argument("--qps", type=int, default=PROTOCOL["qps"])
    ap.add_argument("--baseline", type=int, default=PROTOCOL["baseline"])
    ap.add_argument("--contention", type=int, default=PROTOCOL["contention"])
    ap.add_argument("--blocks", type=int, default=PROTOCOL["blocks"])
    ap.add_argument("--hold", type=int, default=PROTOCOL["hold"], help="seconds each action is held")
    ap.add_argument("--between", type=int, default=PROTOCOL["between"])
    ap.add_argument("--cooldown", type=int, default=PROTOCOL["cooldown"])
    ap.add_argument("--deployment", type=int, choices=range(1, DEPLOYMENTS + 1), help="which part of the study this node runs")
    ap.add_argument("--warm", type=int, default=PROTOCOL["warm"], help="seconds of requests to the victim before each run")
    ap.add_argument("--warm-all", type=int, default=PROTOCOL["warm_all"], help="seconds of requests to all victims before the first run")
    args = ap.parse_args()
    if args.command in ("run", "rehearse") and not args.deployment:
        ap.error(f"{args.command} needs --deployment 1 to {DEPLOYMENTS}")
    args.out = args.out or os.path.join(rc.ROOT, *{"run": ["results-aws-action"]}.get(args.command, ["results-smoke", {"smoke": "action"}.get(args.command, "rehearsal")]))
    if args.command in ("smoke", "run", "rehearse"):
        run(args)
    else:
        {"setup": rc.setup, "calibrate": lambda: calibrate(args), "reset": rc.reset, "teardown": rc.teardown}[args.command]()


if __name__ == "__main__":
    main()
