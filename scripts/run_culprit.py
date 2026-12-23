#!/usr/bin/env python3
"""Runs the culprit attribution pilot (results-aws-culprit/) on a one-node k3s cluster with Online Boutique.
Works on the Lima VM and on an EC2 node; everything is found relative to this file.

  run_culprit.py setup               deploy the four candidate pods and the latency probe
  run_culprit.py run [options]       run the matrix; run it again to resume or to redo invalid runs
  run_culprit.py reset               undo everything a killed run may have left behind
  run_culprit.py teardown            remove the pods

Run as root, after `make -C collector/core all culprit` and scripts/deploy-app.sh.
See the scenarios below and the plan for the timeline of a run. Each run gets a folder with label.json,
blame.jsonl (eBPF) and threads.jsonl (no eBPF); analysis/culprit.py reads them.
"""
import argparse
import json
import os
import random
import signal
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "collector"))
import collector as col  # noqa: E402

BUILD = os.path.join(ROOT, "collector", "core", "build")
CTL = "/run/culprit"
WARM = "/sys/fs/cgroup/culprit_warm"
KUBECTL = ["k3s", "kubectl", "-n", "default"]
FORTIO = "fortio/fortio:1.69.5"
VICTIMS = {"currencyservice": 7000, "productcatalogservice": 3550, "cartservice": 7070, "recommendationservice": 8080}
BURSTABLE, BEST_EFFORT = ["cand-1", "cand-2", "cand-3"], "cand-4"
BURSTS = "1 5000 15000"  # threads, CPU time per burst (us), sleep (us)
# scenario: culprit load, innocent load, innocent's CPUs, innocent is the BestEffort pod
SCENARIOS = {
    "A": dict(culprit="2 1000 0", innocent=None, where="pool", best_effort=False, repeats=2),
    "B": dict(culprit=BURSTS, innocent="3 1000 0", where="elsewhere", best_effort=False, repeats=2),
    "C": dict(culprit=BURSTS, innocent="1 1000 0", where="pool", best_effort=True, repeats=4),
    "D": dict(culprit=BURSTS, innocent="1 200 300", where="pool", best_effort=False, repeats=4),
    "E": dict(culprit=None, innocent="3 1000 0", where="elsewhere", best_effort=False, repeats=2),
}


def sh(cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw).stdout


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


def read(path):
    with open(path) as f:
        return f.read().strip()


def pods_json():
    return json.loads(sh([*KUBECTL, "get", "pods", "-o", "json"]))["items"]


def app_restarts():
    return sorted((p["metadata"]["labels"].get("app", ""), p["metadata"]["uid"],
                   sum(c["restartCount"] for c in p["status"].get("containerStatuses", []))) for p in pods_json())


def cpu_layout(pool_size=1):
    """pool: CPUs on different cores. control: probe and collectors, a core of their own. elsewhere: the rest.
    No two sets share a core, so hyper-threading adds no hidden contention."""
    n = os.cpu_count()

    def core(c):
        try:
            return read(f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list")
        except OSError:
            return str(c)
    pool = [c for c in range(n) if all(core(c) != core(b) for b in range(c))][:pool_size]
    free = [c for c in range(n) if core(c) not in {core(p) for p in pool}]
    control = [c for c in free if core(c) == core(free[-1])] if free else []
    elsewhere = [c for c in free if c not in control]
    if len(elsewhere) < 2:
        sys.exit(f"{n} CPUs are too few: need two cores for the pool, one for control and two more CPUs")
    return {"pool": pool, "elsewhere": elsewhere, "control": control, "all": list(range(n))}


def cpus(layout, name):
    return ",".join(map(str, layout[name]))


def candidate_yaml(name):
    res = "" if name == BEST_EFFORT else "resources: {requests: {cpu: 500m}}"
    return f"""
apiVersion: v1
kind: Pod
metadata: {{name: {name}, labels: {{app: {name}, culprit-pilot: "1"}}}}
spec:
  terminationGracePeriodSeconds: 0
  containers:
  - name: main
    image: docker.io/library/busybox:1.36
    command: [/burn/burn, /ctl/{name}]
    {res}
    volumeMounts: [{{name: burn, mountPath: /burn, readOnly: true}}, {{name: ctl, mountPath: /ctl, readOnly: true}}]
  volumes:
  - {{name: burn, hostPath: {{path: "{BUILD}"}}}}
  - {{name: ctl, hostPath: {{path: {CTL}, type: DirectoryOrCreate}}}}
---"""


def setup():
    os.makedirs(CTL, exist_ok=True)
    probe = f"""
apiVersion: v1
kind: Pod
metadata: {{name: probe, labels: {{app: probe, culprit-pilot: "1"}}}}
spec:
  terminationGracePeriodSeconds: 0
  containers: [{{name: main, image: {FORTIO}, args: [server]}}]
"""
    yaml = "".join(candidate_yaml(c) for c in [*BURSTABLE, BEST_EFFORT]) + probe
    subprocess.run([*KUBECTL, "apply", "-f", "-"], input=yaml, text=True, check=True)
    sh([*KUBECTL, "wait", "--for=condition=Ready", "pod", "-l", "culprit-pilot=1", "--timeout=300s"])
    print("candidates and probe are ready; CPU layout:", cpu_layout())


def teardown():
    reset()
    sh([*KUBECTL, "delete", "pod", "-l", "culprit-pilot=1", "--ignore-not-found"])


def stop_warmer():
    if os.path.isdir(WARM):
        write(WARM + "/cgroup.kill", "1")
        for _ in range(50):
            try:
                os.rmdir(WARM)
                return
            except OSError:
                time.sleep(0.05)


def reset():
    """Thaw every pod, give every pod all CPUs back, restore quotas cut by scenario E, stop the load."""
    os.makedirs(CTL, exist_ok=True)
    for name in [*BURSTABLE, BEST_EFFORT, "warmer"]:
        if os.path.exists(f"{CTL}/{name}"):
            os.unlink(f"{CTL}/{name}")
    if os.path.exists(f"{CTL}/quota.json"):
        for path, old in json.loads(read(f"{CTL}/quota.json")).items():
            if os.path.exists(path):
                write(path, old)
        os.unlink(f"{CTL}/quota.json")
    everything = f"0-{os.cpu_count() - 1}"
    for d in col.find_pod_cgroups().values():
        write(d + "/cgroup.freeze", "0")
        write(d + "/cpuset.cpus", everything)
    stop_warmer()
    time.sleep(0.5)  # the workloads notice within 0.1 s that their control files are gone


def priority(cand, victim):
    """Share of the candidate against the victim where their cgroup paths part, at most 1. A pod's own
    cpu.weight is not enough: all BestEffort pods sit together in one slice of weight 1."""
    a, b = cand.split("/"), victim.split("/")
    i = next(k for k in range(min(len(a), len(b))) if a[k] != b[k])
    pa, pb = "/".join(a[:i + 1]), "/".join(b[:i + 1])
    if read(pa + "/cpu.idle") == "1":
        return 0.0
    return min(1.0, int(read(pa + "/cpu.weight")) / int(read(pb + "/cpu.weight")))


def start_warmer(layout, stop_at):
    os.mkdir(WARM)
    write(WARM + "/cpuset.cpus", cpus(layout, "pool"))
    write(WARM + "/cpu.idle", "1")
    write(f"{CTL}/warmer", f"{len(layout['pool'])} 1000 0 {time.time() + 0.3} {stop_at}\n")
    p = subprocess.Popen([f"{BUILD}/burn", f"{CTL}/warmer"])
    write(WARM + "/cgroup.procs", str(p.pid))
    return p


def tree_ids(d):
    return [os.stat(r).st_ino for r, _, _ in os.walk(d)]


class Latency:
    """One fortio run of gRPC health checks against the victim, on the control CPU."""

    def __init__(self, ip, port, secs, qps):
        self.t0 = time.time()
        self.p = subprocess.Popen(
            [*KUBECTL, "exec", "probe", "--", "fortio", "load", "-quiet", "-grpc", "-healthservice", "", "-qps", str(qps),
             "-c", "8", "-t", f"{secs}s", "-r", "0.00005", "-p", "50,90,95,99", "-json", "-", f"{ip}:{port}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def result(self):
        out, err = self.p.communicate()
        try:
            r = json.loads(out[out.index("{"):])
        except ValueError:
            return {"start": self.t0, "end": time.time(), "error": (err or out)[-400:]}
        h = r["DurationHistogram"]
        codes = r["RetCodes"]
        res = {f"p{q['Percentile']:g}_ms": q["Value"] * 1e3 for q in h["Percentiles"]}
        return {"start": self.t0, "end": time.time(), "n": h["Count"], "mean_ms": h["Avg"] * 1e3, "qps": r["ActualQPS"],
                "failed": h["Count"] - sum(codes.get(k, 0) for k in ("SERVING", "1", "OK")), "codes": codes, **res}


def one_run(args, layout, scen, victim, rep, out):
    spec = dict(SCENARIOS[scen])
    for role in ("culprit", "innocent"):
        if getattr(args, role) and spec[role]:
            spec[role] = getattr(args, role)
    rng = random.Random(f"{args.seed}/{scen}/{victim}/{rep}")
    roles = rng.sample(BURSTABLE, 3)
    culprit = roles[0] if spec["culprit"] else None
    innocent = BEST_EFFORT if spec["best_effort"] else roles[1]
    order = rng.sample(["culprit", "innocent", "none"], 3) if culprit else []

    reset()
    sh([*KUBECTL, "wait", "--for=condition=Ready", "pod", "--all", "--timeout=300s"])
    before = app_restarts()
    items = {p["metadata"]["uid"]: p for p in pods_json()}
    cgs = {u: d for u, d in col.find_pod_cgroups().items()}
    app = {u: items[u]["metadata"]["labels"].get("app", "") for u in items}
    uid = {a: u for u, a in app.items()}
    vdir = cgs[uid[victim]]
    vip = items[uid[victim]]["status"]["podIP"]

    write(vdir + "/cpuset.cpus", cpus(layout, "pool"))
    write(cgs[uid["probe"]] + "/cpuset.cpus", cpus(layout, "control"))
    for c in [*BURSTABLE, BEST_EFFORT]:
        write(cgs[uid[c]] + "/cpuset.cpus", cpus(layout, "pool"))
    write(cgs[uid[innocent]] + "/cpuset.cpus", cpus(layout, spec["where"]))

    length = args.baseline + args.contention + len(order) * (args.freeze + args.between) + 30
    warmer = start_warmer(layout, time.time() + length + 30)
    slots, n = {}, 3
    for u in cgs:
        if u in app and app[u] != victim:
            slots[n] = app[u]
            n += 1
    slots[2], slots[n] = victim, "warmer"
    where = {s: (WARM if a == "warmer" else cgs[uid[a]]) for s, a in slots.items()}
    prio = {a: priority(where[s], vdir) for s, a in slots.items() if a not in (victim, "warmer")}

    name = f"{time.strftime('%Y%m%d-%H%M%S')}_{scen}_{victim}_r{rep}"
    d = os.path.join(out, name)
    os.makedirs(d)
    taskset = ["taskset", "-c", cpus(layout, "control")]
    reasons, phases, procs, victim_quota = [], [], [], None
    try:
        for tool, cmd in (("blame", [f"{BUILD}/blame", "1", "2", *[f"{i}:{s}" for s, w in where.items() for i in tree_ids(w)]]),
                          ("threads", [f"{BUILD}/threads", "10", "2", *[f"{s}:{w}" for s, w in where.items()]])):
            f = open(f"{d}/{tool}.jsonl", "w")
            procs.append(subprocess.Popen(taskset + cmd, stdout=f, stderr=open(f"{d}/{tool}.err", "w")))
        for tool in ("blame", "threads"):
            for _ in range(100):
                if "ready" in open(f"{d}/{tool}.jsonl").read(40):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError(f"{tool} did not start: {open(f'{d}/{tool}.err').read()}")

        def measure(label, secs):
            lat = Latency(vip, VICTIMS[victim], secs, args.qps).result()
            phases.append({"phase": label, **lat})
            if "error" in lat or lat["failed"] > 0.01 * lat["n"]:
                reasons.append(f"latency probe failed in phase {label}")

        t_base = time.time()
        usage0 = col.read_kv(vdir + "/cpu.stat")["usage_usec"]
        idle0 = {c: col.read_kv(cgs[uid[c]] + "/cpu.stat")["usage_usec"] for c in [*BURSTABLE, BEST_EFFORT]}
        measure("baseline", args.baseline - 2)
        usage = (col.read_kv(vdir + "/cpu.stat")["usage_usec"] - usage0) / (time.time() - t_base) / 1e6
        time.sleep(max(0, t_base + args.baseline - time.time()))

        for c, u0 in idle0.items():
            if (col.read_kv(cgs[uid[c]] + "/cpu.stat")["usage_usec"] - u0) / 1e6 > 0.02 * (time.time() - t_base):
                reasons.append(f"{c} was busy in the baseline")

        start = time.time() + 0.5
        stop_at = start + length - args.baseline
        for role, pod in (("culprit", culprit), ("innocent", innocent)):
            if spec[role]:
                write(f"{CTL}/.{pod}", f"{spec[role]} {start} {stop_at}\n")
                os.rename(f"{CTL}/.{pod}", f"{CTL}/{pod}")
        if scen == "E":
            old = read(vdir + "/cpu.max")
            write(f"{CTL}/quota.json", json.dumps({vdir + "/cpu.max": old}))
            quota = max(1000, int(args.throttle * usage * 100000))
            victim_quota = f"{quota} 100000"
            write(vdir + "/cpu.max", victim_quota)
        time.sleep(max(0, start - time.time()))
        measure("contention", args.contention - 3)
        time.sleep(max(0, start + args.contention - time.time()))
        diag_end = time.time()

        for what in order:
            pod = {"culprit": culprit, "innocent": innocent, "none": None}[what]
            t = time.time()
            if pod:
                write(cgs[uid[pod]] + "/cgroup.freeze", "1")
            time.sleep(1)
            if pod and "frozen 1" not in read(cgs[uid[pod]] + "/cgroup.events"):
                reasons.append(f"{pod} did not freeze")
            measure(f"freeze_{what}", args.freeze - 3)
            time.sleep(max(0, t + args.freeze - time.time()))
            if pod:
                write(cgs[uid[pod]] + "/cgroup.freeze", "0")
            time.sleep(args.between)
        if read(vdir + "/cpuset.cpus") != col_format(layout["pool"]):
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
        reset()
        warmer.wait()
        if "interrupted" not in reasons and app_restarts() != before:
            reasons.append("a container restarted")
        write(f"{d}/label.json", json.dumps({
            "scenario": scen, "victim": victim, "repeat": rep, "culprit": culprit,
            "innocent": innocent if spec["innocent"] else None, "frozen_innocent": innocent, "order": order,
            "t_baseline": locals().get("t_base"), "t_inject": locals().get("start"), "t_diag_end": locals().get("diag_end"),
            "slots": slots, "priority": prio, "layout": layout, "victim_usage": locals().get("usage"),
            "victim_quota": victim_quota, "phases": phases, "kernel": os.uname().release,
            "machine": os.uname().machine, "settings": {k: v for k, v in vars(args).items() if k != "command"},
            "valid": not reasons, "invalid_reason": "; ".join(reasons)}, indent=1))
    return reasons


def col_format(cpu_list):
    """The kernel prints consecutive CPUs as a range."""
    s = sorted(cpu_list)
    return f"{s[0]}-{s[-1]}" if len(s) > 1 and s[-1] - s[0] == len(s) - 1 else ",".join(map(str, s))


def done(out, scen, victim, rep):
    for name in os.listdir(out):
        if name.endswith(f"_{scen}_{victim}_r{rep}") and os.path.exists(f"{out}/{name}/label.json"):
            if json.loads(read(f"{out}/{name}/label.json"))["valid"]:
                return True
    return False


def run(args):
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    layout = cpu_layout(args.pool)
    plan = [(s, v, r) for s in args.scenarios for v in args.victims.split(",")
            for r in range(1, (args.repeats or SCENARIOS[s]["repeats"]) + 1)]
    random.Random(args.seed).shuffle(plan)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    sh(["sysctl", "-w", "kernel.bpf_stats_enabled=1"])
    bad = 0
    try:
        for i, (s, v, r) in enumerate(plan, 1):
            if done(out, s, v, r):
                print(f"[{i}/{len(plan)}] {s} {v} r{r}: already done", flush=True)
                continue
            t = time.time()
            reasons = one_run(args, layout, s, v, r, out)
            bad += bool(reasons)
            print(f"[{i}/{len(plan)}] {s} {v} r{r}: {time.time() - t:.0f} s {'INVALID: ' + '; '.join(reasons) if reasons else 'ok'}",
                  flush=True)
            time.sleep(args.cooldown)
    finally:
        reset()
        sh(["sysctl", "-w", "kernel.bpf_stats_enabled=0"])
    print(f"done, {bad} invalid; run it again to redo those" if bad else "done")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["setup", "run", "reset", "teardown"])
    ap.add_argument("--out", default=os.path.join(ROOT, "results-aws-culprit"))
    ap.add_argument("--scenarios", default="ABCDE")
    ap.add_argument("--victims", default=",".join(VICTIMS))
    ap.add_argument("--repeats", type=int, default=0, help="per victim, instead of each scenario's own number")
    ap.add_argument("--seed", type=int, default=20261222)
    ap.add_argument("--pool", type=int, default=1, help="CPUs in the shared pool")
    ap.add_argument("--qps", type=int, default=100)
    ap.add_argument("--baseline", type=int, default=45)
    ap.add_argument("--contention", type=int, default=60)
    ap.add_argument("--freeze", type=int, default=30)
    ap.add_argument("--between", type=int, default=15)
    ap.add_argument("--cooldown", type=int, default=30)
    ap.add_argument("--throttle", type=float, default=0.6, help="scenario E: quota as a share of the victim's own CPU use")
    for role in ("culprit", "innocent"):
        ap.add_argument(f"--{role}", default="", help=f"load of the {role} pod instead of the scenario's own (calibration)")
    args = ap.parse_args()
    if args.command == "run":
        run(args)
    else:
        {"setup": setup, "reset": reset, "teardown": teardown}[args.command]()


if __name__ == "__main__":
    main()
