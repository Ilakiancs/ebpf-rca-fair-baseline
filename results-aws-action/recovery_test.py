#!/usr/bin/env python3
"""Does the study survive what can go wrong? Breaks things around the real runner on a real cluster (AMENDMENT-1.md, "When something fails").

  sudo python3 results-aws-action/recovery_test.py <scratch folder>     about 15 minutes, on the local test VM
  ... <scratch folder> --throw-away-node      on an AWS node that is terminated afterwards. Never on a node that will run the study

Uses very short rehearsal runs, which the analysis never accepts, and looks at no latency. Output of the last run: recovery.txt.
Machines are imitated by giving the runner another node id; everything else is real: signals, kills, kubectl failures, a full disk.
"""
import glob
import json
import os
import shutil
import signal
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = os.path.abspath(sys.argv[1])
SHIM, FLAG = f"{TOP}/bin", "/run/k3s-broken"
SHORT = ("--baseline 6 --contention 8 --blocks 1 --hold 5 --between 1 --cooldown 1 --warm 3 --warm-all 0 "
         f"--victims paymentservice --settings b15-s200-u32 --loads {ROOT}/results-aws-action/loads.json").split()
K = ["/usr/local/bin/k3s", "kubectl", "-n", "default"]
results = []


def launch(out, *args, node=None, setup="", command="rehearse", part=1, short=True):
    """The real runner in its own process, with shorter patience."""
    code = (f"import sys; sys.path.insert(0, {ROOT + '/scripts'!r}); import run_action as ra; ra.PATIENCE, ra.HANG = 12, 5\n"
            + (f"ra.node_id = lambda: {node!r}\n" if node else "") + setup + "\nra.main()")
    env = {**os.environ, "PATH": SHIM + ":" + os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1"}
    with open(f"{TOP}/log", "w") as f:
        return subprocess.Popen([sys.executable, "-u", "-c", code, command, "--deployment", str(part), "--out", out, *(SHORT if short else []), *args],
                                stdout=f, stderr=subprocess.STDOUT, env=env)


def finish(p):
    code = p.wait(400)
    with open(f"{TOP}/log") as f:
        return code, f.read()


def go(out, *args, **kw):
    return finish(launch(out, *args, **kw))


def labels(out):
    got = []
    for d in sorted(glob.glob(f"{out}/*_r[1-4]")):
        try:
            got.append(json.load(open(d + "/label.json")))
        except (OSError, ValueError):
            got.append(None)
    return got


def until(out, phase, extra=0.0, n=1):
    """Wait until run number n has started, then some seconds: 0 is the collectors' start; the clean-up of a run begins 47 to 50 s in."""
    while len(glob.glob(f"{out}/*_r[1-4]/threads.jsonl")) < n:
        time.sleep(0.1)
    time.sleep(phase + extra)


def clean():
    """Nothing left behind: no load, no frozen pod, no collector"""
    left = [f for f in os.listdir("/run/culprit")] if os.path.isdir("/run/culprit") else []
    frozen = [f for f in glob.glob("/sys/fs/cgroup/kubepods*/**/cgroup.freeze", recursive=True) if open(f).read().strip() == "1"]
    procs = subprocess.run(["pgrep", "-x", "blame|threads"], capture_output=True, text=True).stdout.split()
    return not left and not frozen and not procs and not os.path.isdir("/sys/fs/cgroup/culprit_warm")


def events(out):
    return [json.loads(x) for f in glob.glob(f"{out}/journal-*.jsonl") for x in open(f)]


def case(name, f):
    t, out = time.time(), f"{TOP}/{len(results):02d}"
    os.makedirs(out)
    if os.path.exists(FLAG):
        os.unlink(FLAG)
    try:
        ok, seen = f(out)
    except Exception as e:
        ok, seen = False, f"{type(e).__name__}: {e}"
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {name}\n       {seen} ({time.time() - t:.0f} s)", flush=True)
    if not ok:
        print("       log: " + open(f"{TOP}/log").read()[-600:].replace("\n", "\n            "), flush=True)


def why(L):
    return ["cut off" if x is None else "valid" if x["valid"] else x["invalid_reason"][:110] for x in L]


def plain(out):
    c, _ = go(out)
    L = labels(out)
    again = go(out)[1]
    e = [x["event"] for x in events(out)]
    return c == 0 and why(L) == ["valid"] and "0 to do" in again and clean() and e == ["start", "run", "end", "stop", "start", "stop"], f"{why(L)}; started again: nothing to do; journal {e}"


def stopped(how):
    def f(out):
        p = launch(out)
        until(out, 15)
        p.send_signal(how)
        c, _ = finish(p)
        first = why(labels(out))
        left = clean()
        c2, _ = go(out)
        L = why(labels(out))
        n = [x["attempt"] for x in events(out) if x["event"] == "run"]
        want = ["cut off"] if how == signal.SIGKILL else ["interrupted"]
        return c != 0 and c2 == 0 and first == want and L == want + ["valid"] and clean() and n == [1, 1], f"after the stop {first}, node {'clean' if left else 'not clean'}; then {L}, node clean {clean()}; attempts {n}, so it did not count"
    return f


def in_cleanup(out):
    p = launch(out)
    while p.poll() is None and not subprocess.run(["pgrep", "-x", "threads"], capture_output=True).stdout:
        time.sleep(0.1)
    while subprocess.run(["pgrep", "-x", "threads"], capture_output=True).stdout:  # the collectors are stopped first in the clean-up
        time.sleep(0.02)
    p.send_signal(signal.SIGTERM)
    c, _ = finish(p)
    L = why(labels(out))
    return c == 1 and L == ["valid"] and clean(), f"exit {c}, the finished run is kept: {L}"


def cut_label(out):
    go(out)
    f = glob.glob(f"{out}/*/label.json")[0]
    whole = open(f).read()
    open(f, "w").write(whole[:len(whole) // 2])
    c, _ = go(out)
    n = [x["attempt"] for x in events(out) if x["event"] == "run"]
    return c == 0 and why(labels(out)) == ["cut off", "valid"] and n == [1, 1], f"{why(labels(out))}; attempts {n}"


def in_reading(out):
    """kubectl fails for 8 s in the middle, so that at least one latency reading cannot start"""
    p = launch(out)
    until(out, 22)
    with open(FLAG, "w") as g:
        g.write("fail")
    time.sleep(8)
    os.unlink(FLAG)
    c, _ = finish(p)
    L = why(labels(out))
    return c == 0 and len(L) == 2 and L[0].startswith("latency probe failed") and L[1] == "valid" and clean(), f"{L}: repeated in the same session"


def broken(secs, hang=False):
    def f(out):
        # the runner's 8th and last reading (the warm-up is one) breaks kubectl right after it has ended
        p = launch(out, setup=f"""R, N = ra.Latency.result, []
def result(self):
    x = R(self)
    N.append(x)
    if len(N) == 8:
        open({FLAG!r}, "w").write({('hang' if hang else 'fail')!r})
    return x
ra.Latency.result = result""")
        while not os.path.exists(FLAG) and p.poll() is None:
            time.sleep(0.05)
        while glob.glob("/run/culprit/cand-*"):  # the load ends when the run does
            time.sleep(0.1)
        if secs:
            time.sleep(secs)
            os.unlink(FLAG)
        c, log = finish(p)
        L = why(labels(out))
        if os.path.exists(FLAG):
            os.unlink(FLAG)
        if secs:
            return c == 0 and L == ["valid"] and clean(), f"{L}: waited, nothing lost"
        c2, _ = go(out)
        return c == 1 and None not in labels(out) and "stopped" in log and c2 == 0 and labels(out)[-1]["valid"] and clean(), f"{L}, then the runner stopped by itself; cluster back, started again: {why(labels(out))[len(L):]}"
    return f


def no_collector(out):
    bad = f"{TOP}/build"
    shutil.copytree(f"{ROOT}/collector/core/build", bad, dirs_exist_ok=True)
    os.unlink(f"{bad}/blame")
    os.symlink("/bin/false", f"{bad}/blame")
    c, log = go(out, setup=f"ra.rc.BUILD = {bad!r}")
    first = labels(out)
    c2, log2 = go(out)
    counted = all(x and not x["valid"] and not x["interrupted"] and "did not start" in x["invalid_reason"] for x in first)
    return c == 1 and len(first) == 3 and counted and "3 runs in a row failed" in log and c2 == 0 and "no valid run of" in log2 and len(labels(out)) == 3 and clean(), \
        f"{len(first)} failed runs kept and counted ({first[0]['invalid_reason'][:48]}...); stopped after 3 in a row; started again: cell given up"


def pod_dies(out):
    p = launch(out)
    until(out, 14)
    subprocess.run([*K, "exec", "cand-4", "--", "kill", "1"], capture_output=True)
    subprocess.run(["pkill", "-9", "-f", "/burn/burn /ctl/cand-4"], capture_output=True)
    c, _ = finish(p)
    L = why(labels(out))
    return c == 0 and len(L) == 2 and "restarted" in L[0] and L[1] == "valid", f"{L}: repeated in the same session"


def hole(out):
    """The disk is full for a while in the middle, so that rows are lost, but there is room again when the label is written"""
    subprocess.run(["mount", "-t", "tmpfs", "-o", "size=10m", "none", out], check=True)
    try:
        p = launch(out)
        until(out, 12)
        subprocess.run(["dd", "if=/dev/zero", f"of={out}/filler", "bs=4k"], capture_output=True)
        time.sleep(12)
        os.unlink(f"{out}/filler")
        c, _ = finish(p)
        L = why(labels(out))
        return c == 0 and len(L) == 2 and "have a hole" in L[0] and "failed" not in L[0] and L[1] == "valid" and clean(), f"{L}: repeated in the same session"
    finally:
        subprocess.run(["umount", out], check=True)


def disk_full(out):
    subprocess.run(["mount", "-t", "tmpfs", "-o", "size=48k", "none", out], check=True)
    try:
        c, log = go(out)
        first = why(labels(out))
        subprocess.run(["mount", "-o", "remount,size=100m", out], check=True)
        c2, _ = go(out)
        L = why(labels(out))
        return c == 1 and "valid" not in first and c2 == 0 and L[-1] == "valid" and clean(), f"{first}, runner stopped; more space, started again: {L}"
    finally:
        subprocess.run(["umount", out], check=True)


def two_runners(out):
    p = launch(out)
    until(out, 5)
    keep = open(f"{TOP}/log").read()
    c, log = go(out)
    open(f"{TOP}/log", "w").write(keep)
    ok = p.wait(200) == 0
    return c == 1 and "another runner" in log and ok and why(labels(out)) == ["valid"], f"the second one refused; the first one went on: {why(labels(out))}"


def replaced(out):
    """Part 1 begins on machine A, which is lost during its second run. Its results are copied to B, which starts the part again. A cannot come back."""
    two = ["--victims", "paymentservice,adservice"]
    p = launch(out, *two, node="machine-A")
    until(out, 10, n=2)
    p.kill()
    p.wait()
    onb = out + "-B"
    shutil.copytree(out, onb)
    c, log = go(onb, *two, node="machine-B")
    L = labels(onb)
    note = [x for x in events(onb) if x["event"] == "replaces"]
    kept = all(os.path.exists(x.replace(out, onb)) for x in glob.glob(f"{out}/*"))
    nodes = [x and x["node"] for x in L]
    back, said = go(onb, *two, node="machine-A")
    ok = c == 0 and why(L) == ["valid", "cut off", "valid", "valid"] and nodes == ["machine-A", None, "machine-B", "machine-B"] and len(note) == 1 and kept
    return ok and back == 1 and "it goes on there" in said and len(labels(onb)) == 4, f"{why(L)} on {nodes}; noted in the journal; nothing of A lost; A refused afterwards"


def refuses(out):
    for f in ("PREREG.md", "loads.json"):
        shutil.copy(f"{ROOT}/results-aws-action/{f}", out)
    said = []

    def attempt(*args, **kw):
        c, log = go(out, "--loads", f"{out}/loads.json", *args, command="run", short=False, **kw)
        said.append(log.strip().splitlines()[-1][:88])
        return c == 1 and not labels(out)
    a = attempt()
    amend = f"{out}/AMENDMENT-1.md"
    open(amend, "w").write("**Status: draft**\n")
    a &= attempt()
    open(amend, "w").write("**Status: in force**\n")
    a &= attempt("--hold", "5") and attempt("--victims", "adservice")
    os.makedirs(f"{out}/20270101-000000_b15-s200-u32_adservice_r1")
    json.dump({"study": "action", "node": "machine-A", "deployment": 2, "valid": True}, open(f"{out}/20270101-000000_b15-s200-u32_adservice_r1/label.json", "w"))
    c, log = go(out, "--loads", f"{out}/loads.json", command="run", short=False, node="machine-A")
    said.append(log.strip().splitlines()[-1][:88])
    words = ("missing in", "not in force", "--hold 5", "only some victims", "already ran part 2")
    return a and c == 1 and all(w in x for w, x in zip(words, said)) and len(labels(out)) == 1, " | ".join(said)


def analysis(out):
    """The analysis reads these folders, cut-off runs included, and refuses them"""
    said = []
    for d in ("01", "02", "03", "14-B"):  # stopped, killed, cut off, machine replaced
        r = subprocess.run([sys.executable, f"{ROOT}/analysis/action.py", f"{TOP}/{d}"], capture_output=True, text=True)
        said.append((r.returncode, "NOT A RESULT" in r.stdout and "rehearsal" in r.stdout and "Traceback" not in r.stderr))
    return all(x == (1, True) for x in said), "4 folders read without a crash, all refused as rehearsals"


def main():
    if not os.path.isdir("/mnt/lima-cidata") and "--throw-away-node" not in sys.argv:
        sys.exit("only on the local Lima VM, or with --throw-away-node")
    shutil.rmtree(TOP, ignore_errors=True)
    os.makedirs(SHIM)
    with open(f"{SHIM}/k3s", "w") as f:
        f.write(f'#!/bin/sh\ncase "$(cat {FLAG} 2>/dev/null)" in fail) echo "connection refused" >&2; exit 1;; hang) exec sleep 1000;; esac\nexec /usr/local/bin/k3s "$@"\n')
    os.chmod(f"{SHIM}/k3s", 0o755)
    t = time.time()
    case("a run, and starting again when all is done", plain)
    case("stopped by a signal in the middle of a run", stopped(signal.SIGTERM))
    case("killed in the middle of a run, as in a crash or a power cut", stopped(signal.SIGKILL))
    case("label.json cut off in the middle", cut_label)
    case("a signal while a run is being closed", in_cleanup)
    case("kubectl fails for 8 s in the middle of a run", in_reading)
    case("kubectl fails for 6 s at the end of a run", broken(6))
    case("kubectl hangs for 6 s at the end of a run", broken(6, hang=True))
    case("kubectl fails for good at the end of a run", broken(0))
    case("a collector does not start", no_collector)
    case("a container restarts during a run", pod_dies)
    case("the disk is full for a while", hole)
    case("the disk is full for good", disk_full)
    case("a second runner on the same node", two_runners)
    case("the machine is lost and replaced", replaced)
    case("a study run that is not as registered", refuses)
    case("the analysis on interrupted and cut-off runs", analysis)
    print(f"{sum(results)} of {len(results)} passed in {(time.time() - t) / 60:.0f} min; runner {subprocess.run(['sha256sum', ROOT + '/scripts/run_action.py'], capture_output=True, text=True).stdout[:16]}")
    sys.exit(not all(results))


if __name__ == "__main__":
    main()
