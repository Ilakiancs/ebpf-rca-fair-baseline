#!/usr/bin/env python3
"""Analysis of the action study (results-aws-action/): does the best pod to act on depend on the latency goal?

Two pods slow the victim: "burst" runs 5 ms at a time, "short" runs in short slices. Every score sees only the
contention window (plus the healthy baseline for its abstention rule) and names a pod, or nobody:

  share    CPU use on the victim's CPU x priority                    slices   share x mean slice length (N3 of the pilot)
  E1, E2   the victim's waiting charged to whoever ran, all waits / waits over 1 ms (eBPF)       N1   rise of CPU use

Latency removed by an action = 1 - latency with it / latency with nothing done, from geometric means over the blocks
of a run. Naming nobody, or a pod that was not acted on, removes nothing.

  H1  freezing "burst" gives the lower p99 AND freezing "short" the lower mean, in the main setting
  H2  slices for p99 with share for mean removes more than slices for both AND than share for both
  H3  that pair removes at most 5 points less than the eBPF pair (E2 for p99, E1 for mean)

One-sided t-tests at 0.05 on one value per victim, in this order; the first failure ends the testing.

Usage: action.py <runs dir> [--csv FILE] [--unfinished]     action.py --gates <smoke dir>     action.py --selftest
"""
import argparse
import csv
import json
import math
import os
import random
import sys
import tempfile
from statistics import mean, stdev

import culprit as pilot

GOALS = {"p99": "p99_ms", "mean": "mean_ms"}
SCORES = ["share", "slices", "E1", "E2", "N1"]
SHARE_FLOOR = 0.02  # cores
MARGIN = 0.05
MAIN = "b15-s200-u32"
SETTINGS = [f"b{b}-s{s}-u{u}" for b in (15, 35) for s in (200, 1000) for u in (32, 20)]
VICTIMS = 8
NOBODY = pilot.NOBODY
# pair of scores: (for p99, for mean)
PAIRS = {"matched": ("slices", "share"), "slices only": ("slices", "slices"), "share only": ("share", "share"),
         "eBPF matched": ("E2", "E1"), "usage only": ("N1", "N1")}


def gmean(x):
    return math.exp(mean(math.log(v) for v in x))


def t_sf(t, df):
    """P(T > t) for Student's t, by Simpson's rule on the density."""
    if t < 0:
        return 1 - t_sf(-t, df)
    if t > 200:
        return 0.0
    c = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi)
    n = 4000
    h = t / n
    area = sum((1 if i in (0, n) else 4 if i % 2 else 2) * (1 + (i * h) ** 2 / df) ** (-(df + 1) / 2) for i in range(n + 1))
    return max(0.0, 0.5 - c * area * h / 3)


def ttest(x, above=0.0):
    """One-sided test that the mean of x is above a value: (mean, p)."""
    m, s = mean(x), stdev(x)
    if s < 1e-12:
        return m, 0.0 if m > above else 1.0
    return m, t_sf((m - above) / (s / math.sqrt(len(x))), len(x) - 1)


class Run(pilot.Run):
    def __init__(self, d):
        super().__init__(d)
        self.pod = {"burst": self.label["burst"], "short": self.label["short"]}
        self.role = {p: r for r, p in self.pod.items()}

    def share(self, t0, t1):
        a, b = pilot.at(self.thr, t0), pilot.at(self.thr, t1)
        rows = [r for r in self.thr if a["t"] < r["t"] <= b["t"]]
        dt = max(b["t"] - a["t"], 1e-9)
        return {c: self.label["priority"][c] * sum(r["pods"][self.slot[c]][5] for r in rows) / dt / 1e3 for c in self.cands}

    def answers(self):
        """score -> pod named. Quota rule and abstention as in the pilot."""
        lab = self.label
        t0, t1, end = lab["t_baseline"], lab["t_inject"], lab["t_diag_end"]
        named = {"slices" if m == "N3" else m: a[0] for m, a in self.diagnose().items() if m != "N2"}
        score, healthy, t = self.share(t1, end), [], t0
        while t + pilot.HEALTHY_S <= t1 - 1:
            healthy += self.share(t, t + pilot.HEALTHY_S).values()
            t += pilot.HEALTHY_S
        top = max(score, key=score.get)
        clear = score[top] > max([SHARE_FLOOR] + [3 * h for h in healthy]) and self.throttled_share(t1, end) <= 0.5
        return {**named, "share": top if clear else NOBODY}

    def latency(self, action, goal, blocks=None):
        return gmean([p[GOALS.get(goal, goal)] for p in self.label["phases"]
                      if p["phase"] == action and (blocks is None or p["block"] in blocks)])

    def removed(self, role, goal, kind="freeze", blocks=None):
        if role not in self.pod:
            return 0.0
        return 1 - self.latency(f"{kind}_{role}", goal, blocks) / self.latency("none", goal, blocks)

    def noise(self, goal):
        """Spread of the "do nothing" readings of this run, relative: the margin of the "did it help?" check, after CPI2."""
        return stdev(math.log(p[GOALS[goal]]) for p in self.label["phases"] if p["phase"] == "none")

    def regret(self, role, goal):
        """Best action minus this one. Two blocks pick the best, the third measures both."""
        blocks, out = sorted({p["block"] for p in self.label["phases"] if p["block"]}), []
        for held in blocks:
            rest = [b for b in blocks if b != held]
            best = max([*self.pod, NOBODY], key=lambda r: self.removed(r, goal, blocks=rest))
            out.append(self.removed(best, goal, blocks=[held]) - self.removed(role, goal, blocks=[held]))
        return mean(out)

    def cores(self, action, role):
        return mean(p["cores"][self.pod[role]] for p in self.label["phases"] if p["phase"] == action)


def load(root):
    runs = []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if os.path.exists(os.path.join(d, "label.json")):
            with open(os.path.join(d, "label.json")) as f:
                lab = json.load(f)
            if lab.get("study") != "action":
                sys.exit(f"{name} is not a run of the action study")
            if lab["valid"]:
                runs.append(Run(d))
            else:
                print(f"skip {name}: {lab['invalid_reason']}")
    return runs


def table(runs):
    rows = []
    for r in runs:
        lab, ans, cost = r.label, r.answers(), r.cost()
        row = {"run": r.name, "setting": lab["setting"], "victim": lab["victim"], "repeat": lab["repeat"]}
        role = {s: r.role.get(ans[s], NOBODY if ans[s] == NOBODY else "other") for s in SCORES}
        row.update({f"names_{s}": role[s] for s in SCORES})
        for g in [*GOALS, "p95_ms"]:
            row[f"none_{g}"] = r.latency("none", g)
            for kind in ("freeze", "halve"):
                for p in r.pod:
                    row[f"{kind}_{p}_{g}"] = r.removed(p, g, kind)
        for g in GOALS:
            row[f"noise_{g}"] = r.noise(g)
            for s in SCORES:
                row[f"regret_{s}_{g}"] = r.regret(role[s], g)
        for p in r.pod:
            row[f"cores_{p}"] = lab["contention_cores"][p]
            row[f"lost_halved_{p}"] = lab["contention_cores"][p] - r.cores(f"halve_{p}", p)
        row["cpu_ebpf"], row["cpu_proc"] = cost["ebpf"], cost["proc"]
        rows.append(row)
    return rows


def gain(row, score, goal):
    return row.get(f"freeze_{row[f'names_{score}']}_{goal}", 0.0)


def pair(row, name):
    a, b = PAIRS[name]
    return (gain(row, a, "p99") + gain(row, b, "mean")) / 2


def per_victim(rows, f):
    """One value per victim: runs averaged within each setting, then settings weighted equally."""
    cell = {}
    for r in rows:
        cell.setdefault(r["victim"], {}).setdefault(r["setting"], []).append(f(r))
    return {v: mean(mean(x) for x in s.values()) for v, s in cell.items()}


def flip(goal, sign):
    """log(latency with burst frozen / latency with short frozen), signed so that H1 predicts a positive value."""
    return lambda r: sign * math.log((1 - r[f"freeze_burst_{goal}"]) / (1 - r[f"freeze_short_{goal}"]))


def hypotheses(rows):
    """[(name, [(part, mean, p, per-victim values)], holds or None if not tested)]"""
    main_rows = [r for r in rows if r["setting"] == MAIN]

    def part(name, data, f, above=0.0):
        v = per_victim(data, f)
        return (name, *ttest(list(v.values()), above), v)

    def versus(other):
        return lambda r: pair(r, "matched") - pair(r, other)
    tests = [
        ("H1 the best pod flips with the goal", lambda: [part("p99: burst better (log ratio)", main_rows, flip("p99", -1)),
                                                         part("mean: short better (log ratio)", main_rows, flip("mean", 1))]),
        ("H2 matching the score to the goal helps", lambda: [part("matched - slices only", rows, versus("slices only")),
                                                             part("matched - share only", rows, versus("share only"))]),
        ("H3 eBPF is not needed", lambda: [part(f"matched - eBPF matched > -{MARGIN}", rows, versus("eBPF matched"), -MARGIN)])]
    out, going = [], True
    for name, make in tests:
        parts = make()
        holds = all(p < 0.05 for _, _, p, _ in parts) if going else None
        out.append((name, parts, holds))
        going = bool(holds)
    return out


def missing(rows):
    """Cells of the plan without enough runs."""
    victims = {r["victim"] for r in rows}
    lack = [f"{VICTIMS - len(victims)} victims"] if len(victims) < VICTIMS else []
    for v in sorted(victims):
        for s in SETTINGS:
            n = sum(r["victim"] == v and r["setting"] == s for r in rows)
            if n != (2 if s == MAIN else 1):
                lack.append(f"{v} {s}: {n}")
    return lack


def better(row, goal, kind="freeze"):
    return max(("burst", "short"), key=lambda p: row[f"{kind}_{p}_{goal}"])


def accepts_both(row, goal, margin=1):
    """Would a check that only asks whether acting on a pod helped accept either pod? margin: how many times the noise."""
    return min(row[f"freeze_burst_{goal}"], row[f"freeze_short_{goal}"]) > margin * row[f"noise_{goal}"]


def report(rows):
    print("Hypotheses (one value per victim)")
    for name, parts, holds in hypotheses(rows):
        print(f"  {name}: {'not tested, an earlier one failed' if holds is None else 'HOLDS' if holds else 'does not hold'}")
        for label, m, p, v in parts:
            drop = [mean(x for k, x in v.items() if k != out) for out in v]
            shown = "" if holds is None else f"  p {p:.4f}"
            print(f"    {label:<36}{m:+.3f}{shown}  victims {min(v.values()):+.3f} to {max(v.values()):+.3f}, "
                  f"without any one {min(drop):+.3f} to {max(drop):+.3f}")
    n = len(rows)
    print(f"\nEverything below is description, not a test ({n} runs).")
    print(f"\n{'better to freeze: burst (rest: short)':<40}" + "".join(f"{g:>12}" for g in ("p99", "p95", "mean")) + "   same, halving")
    for s in SETTINGS:
        g = [r for r in rows if r["setting"] == s]
        if g:
            count = [[sum(better(r, k, kind) == "burst" for r in g) for k in ("p99", "p95_ms", "mean")] for kind in ("freeze", "halve")]
            print(f"  {s:<38}" + "".join(f"{f'{c}/{len(g)}':>12}" for c in count[0]) + "   " + "  ".join(f"{c}/{len(g)}" for c in count[1]))
    print(f"\n{'score':<10}{'named: burst':>13}{'short':>7}{'nobody':>8}{'other':>7}" + "".join(f"{f'{g} removed':>14}{'regret':>8}{'best':>7}" for g in GOALS))
    for s in SCORES:
        named = [sum(r[f"names_{s}"] == x for r in rows) for x in ("burst", "short", NOBODY, "other")]
        line = f"{s:<10}{named[0]:>13}{named[1]:>7}{named[2]:>8}{named[3]:>7}"
        for g in GOALS:
            line += (f"{mean(per_victim(rows, lambda r: gain(r, s, g)).values()):>14.1%}"
                     f"{mean(per_victim(rows, lambda r: r[f'regret_{s}_{g}']).values()):>8.1%}"
                     f"{sum(r[f'names_{s}'] == better(r, g) for r in rows):>7}")
        print(line)
    print("\npairs, latency removed (average of p99 and mean): "
          + ", ".join(f"{k} {mean(per_victim(rows, lambda r: pair(r, k)).values()):.1%}" for k in PAIRS))
    for g in GOALS:
        both = [accepts_both(r, g, k) for r in rows for k in (0, 1)]
        print(f"check 'did acting on it help?', {g}: accepts both pods in {sum(both[0::2])} of {n} runs, "
              f"{sum(both[1::2])} if the gain must exceed the noise")
    print("CPU lost by halving, cores: " + ", ".join(f"{p} {mean(r[f'lost_halved_{p}'] for r in rows):.3f}" for p in ("burst", "short")))
    print(f"collectors, % of a core: blame probe {mean(r['cpu_ebpf'] for r in rows):.2f}, /proc sampler {mean(r['cpu_proc'] for r in rows):.2f}")


def gates(runs):
    """Checks before registration. Prints nothing that compares the two pods."""
    ok = {}
    seen = {r.label["victim"] for r in runs}
    ok[f"all {VICTIMS} victims answered without failed checks ({len(seen)})"] = len(seen) == VICTIMS
    print(f"{'victim':<24}{'both frozen, p99':>17}{'grouped/spread p99':>20}{'mean':>7}{'short vs target':>17}{'halved: burst':>15}{'short':>7}{'back: burst':>13}{'short':>7}")
    cut, group, off, half, back, cost = [], {g: [] for g in GOALS}, [], [], [], []
    for r in runs:
        use = r.label["contention_cores"]
        cut.append(r.latency("freeze_both", "p99") / r.latency("none", "p99"))
        for g in GOALS:
            group[g].append(r.latency("none_grouped", g) / r.latency("none", g))
        off.append(use["short"] / r.label["target"] - 1)
        h, b = [], []
        for role, pod in r.pod.items():
            h.append(r.cores(f"halve_{role}", role) / use[role])
            after = []
            for p in r.label["phases"]:
                if p["phase"] == f"halve_{role}":  # 1.9 s after the cap is lifted, one 1 s row is all new
                    x, y = pilot.at(r.thr, p["t1"] + 2), pilot.at(r.thr, p["t1"] + r.label["settings"]["between"] - 0.1)
                    s = r.slot[pod]
                    if y["t"] > x["t"]:
                        after.append((y["pods"][s][0] - x["pods"][s][0]) / 1e6 / (y["t"] - x["t"]))
            b.append(mean(after) / use[role] if after else 0.0)
        half += h
        back += b
        cost.append(sum(r.cost().values()))
        print(f"{r.label['victim']:<24}{cut[-1]:>17.2f}{group['p99'][-1]:>20.2f}{group['mean'][-1]:>7.2f}{off[-1]:>+17.1%}"
              f"{h[0]:>15.2f}{h[1]:>7.2f}{b[0]:>13.2f}{b[1]:>7.2f}")
    ok["contention is real: freezing both pods cuts p99 by a third, every victim"] = max(cut) <= 2 / 3
    ok["the short pod's CPU use is within 10% of its target"] = max(map(abs, off)) <= 0.10
    ok["halving leaves 45-55% of the CPU use"] = 0.45 <= min(half) and max(half) <= 0.55
    ok["the load is back within 2 s (at least 90%)"] = min(back) >= 0.90
    ok["collectors use less than 10% of a CPU"] = max(cost) < 10
    print()
    for k, v in ok.items():
        print("pass" if v else "FAIL", k)
    print("note  requests in groups of 8, as in the pilot, against spread out: "
          + ", ".join(f"{g} x{gmean(group[g]):.2f}" for g in GOALS))
    return all(ok.values())


# --- self-test -------------------------------------------------------------------------------------------------------

def fake(root, i, setting, victim, rep, rng, latency, smoke=False, short_ms=0.2, throttled=0.0):
    """One synthetic run. latency: action -> (p99, mean). The burst pod uses 0.23 cores in 5 ms slices."""
    d = os.path.join(root, f"t{i:03d}_{setting}_{victim}_r{rep}")
    os.makedirs(d)
    use = {"3": 0.23, "4": 0.32}
    slice_ms = {"3": 5.0, "4": short_ms}
    with open(f"{d}/threads.jsonl", "w") as f, open(f"{d}/blame.jsonl", "w") as g:
        f.write('{"ready":true}\n')
        g.write('{"ready":true}\n')
        tot, bl = {s: [0, 0, 0] for s in "2345"}, {"3": [0] * 5, "4": [0] * 5}
        for t in range(1000, 1066):
            on, pods = t > 1020, {}
            for s in tot:
                u = (use.get(s, 0.03) if on or s not in use else 0.0005) * rng.uniform(0.95, 1.05)
                tot[s][0] += int(u * 1e6)
                pods[s] = [*tot[s], u * 1e3, 1, u * 1e3, u * 1e3 * slice_ms.get(s, 0.1)]
            tot["2"][2] += 400000 if on else 5000
            tot["2"][1] += int(400000 * throttled) if on else 0
            pods["2"][:3] = tot["2"]
            f.write(json.dumps({"t": t, "cpu_ms": t * 10.0, "vcpus": [0], "pods": pods}) + "\n")
            if on:
                for s, a, b in (("3", 150, 140), ("4", 170, 5)):  # ms of waiting per s: all, over 1 ms
                    bl[s] = [bl[s][0] + a * 1000, 0, bl[s][2] + b * 1000, 0, 0]
            g.write(json.dumps({"t": t, "waits": [1, 0, 1, 0], "blame": bl, "cost": [t * 5.0, 0]}) + "\n")
    pods = {"burst": "cand-2", "short": "cand-1"}
    phases = [{"phase": a, "block": b, "p99_ms": p99 * rng.uniform(0.97, 1.03), "p95_ms": p99 * 0.8, "mean_ms": m * rng.uniform(0.99, 1.01),
               "cores": {"cand-2": 0.23 * (0.5 if a == "halve_burst" else 0 if a == "freeze_burst" else 1),
                         "cand-1": 0.32 * (0.5 if a == "halve_short" else 0 if a == "freeze_short" else 1)}, "t1": 1030}
              for b in (1, 2, 3) for a, (p99, m) in latency.items()]
    with open(f"{d}/label.json", "w") as f:
        json.dump({"study": "action", "smoke": smoke, "registered": True, "setting": setting, "victim": victim, "repeat": rep, **pods,
                   "target": 0.32, "t_baseline": 1000, "t_inject": 1020, "t_diag_end": 1065, "settings": {"between": 4},
                   "slots": {"2": victim, "3": "cand-2", "4": "cand-1", "5": "web"}, "priority": {"cand-1": 1.0, "cand-2": 1.0, "web": 1.0},
                   "contention_cores": {"burst": 0.23, "short": 0.32}, "phases": phases, "valid": True, "invalid_reason": ""}, f)


def study(root, effect, seed=1, **kw):
    """A complete synthetic study. effect: 1 = the best pod flips with the goal, 0 = the two pods are equal."""
    rng, i = random.Random(seed), 0
    for v in range(VICTIMS):
        tilt = rng.uniform(0.7, 1.3) * effect
        for s in SETTINGS:
            for rep in (1, 2) if s == MAIN else (1,):
                a, b = 1 + 0.4 * tilt, 1 + 0.15 * tilt
                fake(root, i, s, f"v{v}", rep, rng, {"none": (10, 3.2), "freeze_burst": (5, 2 * b), "freeze_short": (5 * a, 2),
                                                     "halve_burst": (7, 2.6 * b), "halve_short": (7 * a, 2.6)}, **kw)
                i += 1


def selftest():
    def rows_of(effect, **kw):
        with tempfile.TemporaryDirectory() as root:
            study(root, effect, **kw)
            return table(load(root))
    flips, equal, capped = rows_of(1), rows_of(0), rows_of(1, throttled=0.9)
    report(flips)
    h, h0 = hypotheses(flips), hypotheses(equal)
    r = flips[0]
    rng, hits = random.Random(5), 0
    for _ in range(2000):
        hits += ttest([rng.gauss(0, 1) for _ in range(8)])[1] < 0.05
    reverse = hypotheses([{**x, **{f"freeze_{p}_{g}": x[f"freeze_{q}_{g}"] for g in GOALS for p, q in (("burst", "short"), ("short", "burst"))}}
                          for x in flips])
    with tempfile.TemporaryDirectory() as root:
        for v in range(VICTIMS):
            fake(root, v, MAIN, f"v{v}", 1, random.Random(v), {"none": (10, 3), "none_grouped": (12, 3), "freeze_both": (3, 1),
                                                                "halve_burst": (1, 1), "halve_short": (1, 1)}, smoke=True)
        print()
        smoke_ok = gates(load(root))
    checks = {
        "t distribution: 1.895 at 7 df is 0.05, 2.998 is 0.01": abs(t_sf(1.8946, 7) - 0.05) < 1e-4 and abs(t_sf(2.998, 7) - 0.01) < 1e-4
        and abs(t_sf(-1.8946, 7) - 0.95) < 1e-4,
        "the t-test errs in about 5% of cases without an effect": 0.035 < hits / 2000 < 0.065,
        "72 runs, nothing missing": len(flips) == 72 and not missing(flips),
        "a missing run is noticed": len(missing(flips[1:])) == 1,
        "share names the short pod, slices the burst pod": all(x["names_share"] == "short" and x["names_slices"] == "burst" for x in flips),
        "all waits name the short pod, slow waits the burst pod": all(x["names_E1"] == "short" and x["names_E2"] == "burst" for x in flips),
        "latency removed is right": abs(mean(x["freeze_burst_p99"] for x in flips) - 0.5) < 0.01,
        "regret is near 0 for the best pod and right for the other": abs(mean(x["regret_slices_p99"] for x in flips)) < 0.01
        and abs(mean(x["regret_share_p99"] - (x["freeze_burst_p99"] - x["freeze_short_p99"]) for x in flips)) < 0.01,
        "all three hypotheses hold when the best pod flips": [x[2] for x in h] == [True, True, True],
        "H1 fails without an effect and testing stops": [x[2] for x in h0] == [False, None, None],
        "H1 fails when the flip goes the other way": reverse[0][2] is False,
        "settings are weighted equally": abs(per_victim([{"victim": 1, "setting": "a", "x": 1}, {"victim": 1, "setting": "a", "x": 1},
                                                         {"victim": 1, "setting": "b", "x": 4}], lambda q: q["x"])[1] - 2.5) < 1e-9,
        "a victim stopped by its own quota gives nobody, which removes nothing": all(x[f"names_{s}"] == NOBODY and gain(x, s, "p99") == 0
                                                                                   for x in capped for s in SCORES),
        "a gain within the noise does not count as help": accepts_both({"freeze_burst_p99": 0.5, "freeze_short_p99": 0.1, "noise_p99": 0.05}, "p99")
        and not accepts_both({"freeze_burst_p99": 0.5, "freeze_short_p99": 0.1, "noise_p99": 0.12}, "p99"),
        "halving loses half the CPU": abs(r["lost_halved_short"] - 0.16) < 1e-9,
        "gates pass on a healthy smoke set": smoke_ok,
    }
    print()
    for k, v in checks.items():
        print("ok  " if v else "FAIL", k)
    sys.exit(not all(checks.values()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?")
    ap.add_argument("--csv")
    ap.add_argument("--gates", action="store_true", help="check smoke runs instead")
    ap.add_argument("--unfinished", action="store_true", help="show an incomplete or unregistered set of runs anyway")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        selftest()
    if not args.root:
        ap.error("give the folder with the runs")
    runs = load(args.root)
    if not runs:
        sys.exit("no valid runs")
    if any(r.label["smoke"] != args.gates for r in runs):
        sys.exit("gate runs need --gates, and --gates needs gate runs: the two are never mixed")
    if args.gates:
        sys.exit(not gates(runs))
    rows = table(runs)
    lack = missing(rows) + ([] if all(r.label["registered"] for r in runs) else ["not registered"])
    if lack:
        print(f"NOT A RESULT: {len(lack)} gaps, e.g. " + "; ".join(lack[:4]))
        if not args.unfinished:
            sys.exit("Nothing is shown before the study is complete, so that nobody can stop early on a good day (--unfinished overrides).")
    report(rows)
    if args.csv:
        with open(args.csv, "w", newline="") as f:
            w = csv.DictWriter(f, rows[0].keys())
            w.writeheader()
            w.writerows(rows)


if __name__ == "__main__":
    main()
