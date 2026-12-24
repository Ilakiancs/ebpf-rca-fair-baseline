#!/usr/bin/env python3
"""Analysis of the culprit attribution pilot (results-aws-culprit/).

Every method gets the victim and has to name the pod that made it wait for a CPU, or nobody, from the
contention window of a run (plus its healthy baseline). A higher score means more suspect:

  N1  usage             rise of the pod's CPU use over the baseline (cores)
  N2  correlation       of the pod's CPU use with the victim's PSI cpu.some, 1 s rows, baseline and contention
  N3  expected delay    CPU use on the victim's CPUs x mean slice length x priority against the victim
  E1  summed blame      the victim's waiting time charged to whoever ran meanwhile (ms per s)
  E2  slow-wait blame   the same, waits longer than 1 ms only

Rules shared by all methods:
  quota     if more than half of the victim's stall time was its own quota (cpu.stat throttled_usec against
            PSI cpu.some), the answer is "nobody"
  abstain   "nobody" if the top score is below 3 times the largest score of any candidate in a healthy 5 s
            window of the same run, or below FLOOR (N2: if no correlation is positive)

Usage: culprit.py <runs dir> [--csv FILE] [--detail]      culprit.py --selftest
"""
import argparse
import json
import os
import random
import sys
import tempfile

METHODS = ["N1", "N2", "N3", "E1", "E2"]
FLOOR = {"N1": 0.02, "N3": 0.02, "E1": 1.0, "E2": 1.0}  # cores, ms, ms/s, ms/s; to be frozen after the smoke runs
NOT_CANDIDATES = {"loadgenerator", "probe", "warmer"}
THR_ALL, THR_1MS = 0, 2  # columns of the blame probe
HEALTHY_S = 5
NOBODY = "nobody"


def jsonl(path):
    rows = []
    with open(path) as f:
        for line in f:
            if line.startswith('{"t"') and line.endswith("}\n"):
                try:
                    rows.append(json.loads(line))
                except ValueError:  # two lines cut off by a full disk and joined
                    pass
    return rows


def at(rows, t):
    """Last row at or before t (the first one if there is none)."""
    best = rows[0]
    for r in rows:
        if r["t"] > t:
            break
        best = r
    return best


def corr(x, y):
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxx, syy = sum((a - mx) ** 2 for a in x), sum((b - my) ** 2 for b in y)
    if sxx <= 0 or syy <= 0:
        return 0.0
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sxx * syy) ** 0.5


class Run:
    def __init__(self, d):
        self.name = os.path.basename(d)
        with open(os.path.join(d, "label.json")) as f:
            self.label = json.load(f)
        self.blame = jsonl(os.path.join(d, "blame.jsonl"))
        self.thr = jsonl(os.path.join(d, "threads.jsonl"))
        self.slot = {a: s for s, a in self.label["slots"].items()}
        self.cands = [a for a in self.slot if a != self.label["victim"] and a not in NOT_CANDIDATES]

    def window(self, t0, t1):
        """Scores of N1 (absolute use), N3, E1 and E2 per candidate in [t0, t1]."""
        a, b = at(self.thr, t0), at(self.thr, t1)
        ba, bb = at(self.blame, t0), at(self.blame, t1)
        rows = [r for r in self.thr if a["t"] < r["t"] <= b["t"]]
        dt, dtb = max(b["t"] - a["t"], 1e-9), max(bb["t"] - ba["t"], 1e-9)
        out = {}
        for c in self.cands:
            s = self.slot[c]
            blame = [bb["blame"].get(s, [0] * 5)[k] - ba["blame"].get(s, [0] * 5)[k] for k in (THR_ALL, THR_1MS)]
            out[c] = {"N1": (b["pods"][s][0] - a["pods"][s][0]) / 1e6 / dt,
                      "N3": self.label["priority"][c] * sum(r["pods"][s][6] for r in rows) / dt / 1e3,
                      "E1": blame[0] / 1e3 / dtb, "E2": blame[1] / 1e3 / dtb}
        return out

    def correlation(self, t0, t1):
        rows = [r for r in self.thr if t0 <= r["t"] <= t1]
        v = self.slot[self.label["victim"]]
        d = [(p, q) for p, q in zip(rows, rows[1:])]
        psi = [q["pods"][v][2] - p["pods"][v][2] for p, q in d]
        return {c: corr([q["pods"][self.slot[c]][0] - p["pods"][self.slot[c]][0] for p, q in d], psi) for c in self.cands}

    def throttled_share(self, t0, t1):
        a, b = at(self.thr, t0), at(self.thr, t1)
        v = self.slot[self.label["victim"]]
        stall = b["pods"][v][2] - a["pods"][v][2]
        return (b["pods"][v][1] - a["pods"][v][1]) / stall if stall > 0 else 0.0

    def diagnose(self):
        """method -> (answer, answer without the quota rule, scores, abstention threshold)"""
        lab = self.label
        t0, t1, end = lab["t_baseline"], lab["t_inject"], lab["t_diag_end"]
        fault = self.window(t1, end)
        base = self.window(t0, t1 - 1)
        healthy = []
        t = t0
        while t + HEALTHY_S <= t1 - 1:
            healthy.append(self.window(t, t + HEALTHY_S))
            t += HEALTHY_S
        quota = self.throttled_share(t1, end) > 0.5
        out = {}
        for m in METHODS:
            if m == "N2":
                score, limit = self.correlation(t0, end), 0.0
            elif m == "N1":
                score = {c: fault[c][m] - base[c][m] for c in self.cands}
                limit = max([FLOOR[m]] + [3 * (h[c][m] - base[c][m]) for h in healthy for c in self.cands])
            else:
                score = {c: fault[c][m] for c in self.cands}
                limit = max([FLOOR[m]] + [3 * h[c][m] for h in healthy for c in self.cands])
            top = max(score, key=score.get)
            raw = top if score[top] > limit else NOBODY
            out[m] = (NOBODY if quota else raw, raw, score, limit)
        return out

    def p99(self, phase):
        return next((p.get("p99_ms") for p in self.label["phases"] if p["phase"] == phase), None)

    def relief(self):
        """ms of victim p99 gained by freezing each role, against freezing nothing; None in scenario E."""
        none = self.p99("freeze_none")
        if none is None or self.p99("freeze_culprit") is None:
            return None
        return {r: none - self.p99(f"freeze_{r}") for r in ("culprit", "innocent")}

    def cost(self):
        """CPU of each collector in the contention window, % of one core."""
        t1, end = self.label["t_inject"], self.label["t_diag_end"]
        a, b, x, y = at(self.blame, t1), at(self.blame, end), at(self.thr, t1), at(self.thr, end)
        return {"ebpf": (sum(b["cost"]) - sum(a["cost"])) / (b["t"] - a["t"]) / 10,
                "proc": (y["cpu_ms"] - x["cpu_ms"]) / (y["t"] - x["t"]) / 10}


def verdict(e2, n3, n=16):
    """The rule of the plan, for one scenario with 16 runs; scaled when a test uses fewer."""
    k = n / 16
    if e2 >= 13 * k and n3 <= e2 - 5 * k:
        return "per-event data needed"
    if n3 >= 13 * k and n3 >= e2 - 2 * k:
        return "not needed"
    return "unclear"


def load(root):
    runs = []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if not os.path.exists(os.path.join(d, "label.json")):
            continue
        r = Run(d)
        if r.label["valid"]:
            runs.append(r)
        else:
            print(f"skip {name}: {r.label['invalid_reason']}")
    return runs


def report(runs, detail=False, csv=None):
    rows = []
    for r in runs:
        lab, dia, rel, cost = r.label, r.diagnose(), r.relief(), r.cost()
        truth = lab["culprit"] or NOBODY
        row = {"run": r.name, "scenario": lab["scenario"], "victim": lab["victim"], "truth": truth,
               "innocent": lab["innocent"] or "", "throttled_share": r.throttled_share(lab["t_inject"], lab["t_diag_end"])}
        for m in METHODS:
            row[m], row[m + "_raw"] = dia[m][0], dia[m][1]
        row["relief_culprit"], row["relief_innocent"] = (rel["culprit"], rel["innocent"]) if rel else (None, None)
        row["confirmed"] = bool(rel and rel["culprit"] > rel["innocent"])
        for p in ("baseline", "contention", "freeze_none", "freeze_culprit", "freeze_innocent"):
            row["p99_" + p] = r.p99(p)
        row["cpu_ebpf"], row["cpu_proc"] = cost["ebpf"], cost["proc"]
        rows.append(row)
        if detail:
            print(f"\n{r.name}: culprit {truth}, innocent {row['innocent'] or '-'}, "
                  f"own quota {row['throttled_share']:.0%} of stall")
            for m in METHODS:
                ans, raw, score, limit = dia[m]
                top = sorted(score, key=score.get, reverse=True)[:3]
                print(f"  {m} -> {ans:<8}{'' if ans == raw else '(' + raw + ' without the quota rule) '}"
                      f"limit {limit:.3g}: " + ", ".join(f"{c} {score[c]:.3g}" for c in top))
            print("  p99 ms: " + ", ".join(f"{k[4:]} {row[k]:.2f}" for k in row if k.startswith("p99_") and row[k] is not None))
    print(f"\n{'scenario':<10}{'runs':>5}" + "".join(f"{m:>6}" for m in METHODS) + f"{'label confirmed':>18}  verdict")
    for s in sorted({x["scenario"] for x in rows}):
        g = [x for x in rows if x["scenario"] == s]
        ok = {m: sum(x[m] == x["truth"] for x in g) for m in METHODS}
        conf = sum(x["confirmed"] for x in g)
        v = ""
        if s == "D":
            v = "exploratory, no verdict"
        elif s == "C":
            v = verdict(ok["E2"], ok["N3"], len(g)) if conf >= 0.75 * len(g) else "none: labels not confirmed"
            v += "" if len(g) == 16 else f"  (only {len(g)} runs: not a result)"
        print(f"{s:<10}{len(g):>5}" + "".join(f"{ok[m]:>6}" for m in METHODS)
              + (f"{conf:>18}" if s != "E" else f"{'-':>18}") + f"  {v}")
    wrong = {m: sum(x[m + "_raw"] != NOBODY for x in rows if x["scenario"] == "E") for m in METHODS}
    print("\nE without the quota rule, pods wrongly accused: " + ", ".join(f"{m} {wrong[m]}" for m in METHODS))
    if rows:
        for k, what in (("cpu_ebpf", "blame probe"), ("cpu_proc", "/proc sampler")):
            print(f"{what}: {sum(x[k] for x in rows) / len(rows):.2f}% of a core on average")
    if csv:
        import csv as c
        with open(csv, "w", newline="") as f:
            w = c.DictWriter(f, rows[0].keys())
            w.writeheader()
            w.writerows(rows)
    return rows


def fake(root, scen, i, slow_culprit=300, slow_innocent=40, all_innocent=350, delay=(900, 850), throttled=0.0):
    """One synthetic run with known answers: rates per second of the culprit (slot 3) and innocent (slot 4)."""
    d = os.path.join(root, f"t{i:03d}_{scen}")
    os.makedirs(d)
    e = scen == "E"
    rng = random.Random(i)
    with open(f"{d}/threads.jsonl", "w") as f, open(f"{d}/blame.jsonl", "w") as g:
        f.write('{"ready":true,"threads":3}\n')
        g.write('{"ready":true}\n')
        tot = {s: [0, 0, 0] for s in "2345"}
        bl = {"3": [0] * 5, "4": [0] * 5, "0": [0] * 5}
        for t in range(1000, 1110):
            on = t > 1045
            use = {"2": 0.1, "3": 0.5 if on and not e else 0.001, "4": 1.2 if on else 0.001, "5": 0.05}
            for s in tot:
                tot[s][0] += int(1e6 * use[s] * rng.uniform(0.9, 1.1))
            stall = 400000 if on else 5000
            tot["2"][2] += int(stall * rng.uniform(0.8, 1.2))
            tot["2"][1] += int(stall * throttled) if on else 0
            dl = {"3": delay[0] * 1e3 if on and not e else 0.1, "4": delay[1] * 1e3 if on and not e else 0.1, "2": 1, "5": 0.2}
            f.write(json.dumps({"t": t, "cpu_ms": t * 2.0, "vcpus": [0, 1],
                                "pods": {s: [*tot[s], 0, 1, 0, dl[s]] for s in tot}}) + "\n")
            if on and not e:
                for s, a, b in (("3", 320, slow_culprit), ("4", all_innocent, slow_innocent)):
                    bl[s] = [bl[s][0] + a * 1000, 0, bl[s][2] + b * 1000, 0, 0]
            g.write(json.dumps({"t": t, "waits": [1, 0, 1, 0], "blame": bl, "cost": [t * 1.0, t * 1.0]}) + "\n")
    phases = [{"phase": "baseline", "p99_ms": 1}, {"phase": "contention", "p99_ms": 9}]
    if not e:
        phases += [{"phase": "freeze_none", "p99_ms": 9}, {"phase": "freeze_culprit", "p99_ms": 2}, {"phase": "freeze_innocent", "p99_ms": 8}]
    with open(f"{d}/label.json", "w") as f:
        json.dump({"scenario": scen, "victim": "v", "culprit": None if e else "cand-1", "innocent": "cand-2",
                   "t_baseline": 1000, "t_inject": 1045, "t_diag_end": 1105, "slots": {"2": "v", "3": "cand-1", "4": "cand-2", "5": "web"},
                   "priority": {"cand-1": 1.0, "cand-2": 1.0, "web": 1.0}, "phases": phases, "valid": True, "invalid_reason": ""}, f)


def selftest():
    with tempfile.TemporaryDirectory() as root:
        for i in range(16):
            fake(root, "D", i, delay=(900, 850) if i < 6 else (850, 900))
        fake(root, "E", 90, throttled=0.9)
        fake(root, "E", 91, throttled=0.0)
        rows = report(load(root))
    d = [x for x in rows if x["scenario"] == "D"]
    e = [x for x in rows if x["scenario"] == "E"]
    n = {m: sum(x[m] == "cand-1" for x in d) for m in METHODS}
    checks = {
        "usage names the busier pod": n["N1"] == 0,
        "expected delay follows the delay column": n["N3"] == 6,
        "summed blame is misled, slow-wait blame is not": n["E1"] == 0 and n["E2"] == 16,
        "relief confirms the labels": all(x["confirmed"] and x["relief_culprit"] == 7 for x in d),
        "quota rule answers nobody": all(e[0][m] == NOBODY for m in METHODS),
        "without quota, blame and delay abstain in E": all(e[1][m] == NOBODY for m in ("N3", "E1", "E2")),
        "without quota, usage accuses the busy pod in E": e[1]["N1"] == "cand-2",
        "verdicts": (verdict(16, 11), verdict(16, 12), verdict(15, 13), verdict(13, 8), verdict(12, 2), verdict(10, 13))
        == ("per-event data needed", "unclear", "not needed", "per-event data needed", "unclear", "not needed"),
        "cost in % of a core": abs(rows[0]["cpu_ebpf"] - 0.2) < 1e-9 and abs(rows[0]["cpu_proc"] - 0.2) < 1e-9,
    }
    print()
    for k, v in checks.items():
        print("ok  " if v else "FAIL", k)
    sys.exit(not all(checks.values()))


def write_tex(rows, path):
    names = {"A": "A: plain", "B": "B: busy elsewhere", "C": "C: low priority", "D": "D: short slices (expl.)", "E": "E: no culprit"}
    out = ["% Generated by analysis/culprit.py; do not edit by hand.", r"\begin{tabular}{@{}lrrrrrrr@{}}", r"\toprule",
           r" & & \multicolumn{3}{c}{Without eBPF} & \multicolumn{2}{c}{eBPF} & \\", r"\cmidrule(lr){3-5}\cmidrule(lr){6-7}",
           r"Scenario & Runs & Usage & Corr. & \textbf{Slices} & All waits & \textbf{Slow waits} & Confirmed \\", r"\midrule"]
    for s, name in names.items():
        g = [x for x in rows if x["scenario"] == s]
        ok = [str(sum(x[m] == x["truth"] for x in g)) for m in METHODS]
        out.append(" & ".join([name, str(len(g)), *ok, "--" if s == "E" else str(sum(x["confirmed"] for x in g))]) + r" \\")
    with open(path, "w") as f:
        f.write("\n".join([*out, r"\bottomrule", r"\end{tabular}"]) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?")
    ap.add_argument("--csv")
    ap.add_argument("--tex", help="write the paper's table")
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        selftest()
    if not args.root:
        ap.error("give the folder with the runs")
    runs = load(args.root)
    if not runs:
        sys.exit("no valid runs")
    rows = report(runs, args.detail, args.csv)
    if args.tex:
        write_tex(rows, args.tex)


if __name__ == "__main__":
    main()
