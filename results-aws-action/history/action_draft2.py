#!/usr/bin/env python3
"""FROZEN COPY of analysis/action.py as of draft 2 (commit de94926), so that the figures of draft 2 can be reproduced. Not used by the study.

Analysis of the action study (results-aws-action/): does the best pod to act on depend on the latency goal?

Two pods slow the victim: "burst" runs 5 ms at a time, "short" runs in short slices. Every score sees only the
contention window (plus the healthy baseline for its abstention rule) and names a pod, or nobody:

  share    CPU use on the victim's CPU x priority                    slices   share x mean slice length (N3 of the pilot)
  E1, E2   the victim's waiting charged to whoever ran, all waits / waits over 1 ms (eBPF)       N1   rise of CPU use

Latency removed by an action = 1 - latency with it / latency with nothing done, from geometric means over the blocks
of a run. Naming nobody, or a pod that was not acted on, removes nothing.

  H1  freezing "burst" gives the lower p99 AND freezing "short" the lower mean, in the main setting
  H2  share beats slices on the mean AND slices beats share at p99

One-sided t-tests at 0.05 on one value per victim: H1 first, H2 only if H1 holds. What is lost without eBPF (H3 of the
registration) is exploratory: estimated and described, never decided. Whether an effect exists and whether it is large
enough to matter are reported separately. Rules and wording follow results-aws-action/PREREG.md as changed by AMENDMENT-1.md.

Usage: action.py <runs dir> [--csv FILE] [--unfinished]     action.py --gates <smoke dir>     action.py --selftest
"""
import argparse
import csv
import functools
import json
import math
import os
import random
import sys
import tempfile
from statistics import mean, stdev

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "analysis"))
import culprit as pilot  # noqa: E402

GOALS = {"p99": "p99_ms", "mean": "mean_ms"}
SCORES = ["share", "slices", "E1", "E2", "N1"]
ACTIONS = ["none", "freeze_burst", "freeze_short", "halve_burst", "halve_short"]
SHARE_FLOOR = 0.02  # cores
SIZES = {"log": (0.05, 0.10, 0.15), "points": (0.02, 0.05, 0.10)}  # is the effect larger than this? The middle one is the main one
CONSISTENT = 0.75  # share of the victims that must point the predicted way in both halves of H1
ATTEMPTS = 3  # as in scripts/run_action.py
MIN_VICTIMS = 7  # with fewer, a hypothesis is inconclusive
MAIN = "b15-s200-u32"
SETTINGS = [f"b{b}-s{s}-u{u}" for b in (15, 35) for s in (200, 1000) for u in (32, 20)]
VICTIMS = 8
NOBODY = pilot.NOBODY
# pair of scores: (for p99, for mean)
PAIRS = {"matched": ("slices", "share"), "slices only": ("slices", "slices"), "share only": ("share", "share"),
         "eBPF matched": ("E2", "E1"), "usage only": ("N1", "N1")}


# goal -> score with and without eBPF
PROC, EBPF = {"p99": "slices", "mean": "share"}, {"p99": "E2", "mean": "E1"}


def gmean(x):
    return math.exp(mean(math.log(v) for v in x))


def t_sf(t, df):
    """P(T > t) for Student's t with a whole number of degrees of freedom, by its closed form."""
    a = math.atan(t / math.sqrt(df))
    c, term, total = math.cos(a) ** 2, 1.0, 0.0
    for k in range(df // 2):
        total += term
        term *= c * ((2 * k + 2) / (2 * k + 3) if df % 2 else (2 * k + 1) / (2 * k + 2))
    inside = 2 / math.pi * (a + math.sin(a) * math.cos(a) * total) if df % 2 else math.sin(a) * total
    return max(0.0, (1 - inside) / 2)


def ttest(x, above=0.0):
    """One-sided test that the mean of x is above a value: (mean, p). Values without any spread are never evidence: p = 1."""
    m, s = mean(x), stdev(x)
    return m, 1.0 if s < 1e-12 else t_sf((m - above) / (s / math.sqrt(len(x))), len(x) - 1)


@functools.lru_cache(None)
def t_crit(alpha, df):
    lo, hi = 0.0, 100.0
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if t_sf(mid, df) > alpha else (lo, mid)
    return hi


def interval(x, alpha):
    """Two-sided interval with alpha left out on each side."""
    half = t_crit(alpha, len(x) - 1) * stdev(x) / math.sqrt(len(x))
    return mean(x) - half, mean(x) + half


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

    def flips(self, goal, kind="freeze"):
        """Per block: log ratio of latency between acting on the two pods, positive where H1 predicts it."""
        sign = -1 if goal == "p99" else 1
        return [sign * math.log(self.latency(f"{kind}_burst", goal, [b]) / self.latency(f"{kind}_short", goal, [b]))
                for b in sorted({p["block"] for p in self.label["phases"] if p["block"]})]

    def worse(self, role, goal):
        """Latency removed by `role` minus by the worse pod. Two blocks pick the worse pod, the third measures both."""
        blocks, out = sorted({p["block"] for p in self.label["phases"] if p["block"]}), []
        for held in blocks:
            rest = [b for b in blocks if b != held]
            bad = min(self.pod, key=lambda r: self.removed(r, goal, blocks=rest))
            out.append(self.removed(role, goal, blocks=[held]) - self.removed(bad, goal, blocks=[held]))
        return mean(out)

    def own_limit(self, action):
        """Time the victim was stopped by its own CPU limit while this action was held, ms per s."""
        slot, out = next(k for k, v in self.label["slots"].items() if v == self.label["victim"]), []
        for p in self.label["phases"]:
            if p["phase"] == action:
                a, b = pilot.at(self.thr, p["t0"]), pilot.at(self.thr, p["t1"])
                out.append((b["pods"][slot][1] - a["pods"][slot][1]) / 1e3 / max(b["t"] - a["t"], 1e-9))
        return mean(out)

    def cores(self, action, role):
        return mean(p["cores"][self.pod[role]] for p in self.label["phases"] if p["phase"] == action)


def load(root):
    """Valid runs, and the cells (victim, setting, repeat) given up after too many invalid runs."""
    runs, failed = [], {}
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
                if "interrupted" not in lab["invalid_reason"]:
                    cell = lab["victim"], lab["setting"], lab["repeat"]
                    failed[cell] = failed.get(cell, 0) + 1
    return runs, {c for c, n in failed.items() if n >= ATTEMPTS}


def table(runs):
    rows = []
    for r in runs:
        lab, ans, cost = r.label, r.answers(), r.cost()
        row = {"run": r.name, "setting": lab["setting"], "victim": lab["victim"], "repeat": lab["repeat"], "deployment": lab.get("deployment")}
        role = {s: r.role.get(ans[s], NOBODY if ans[s] == NOBODY else "other") for s in SCORES}
        row.update({f"names_{s}": role[s] for s in SCORES})
        for g in [*GOALS, "p95_ms"]:
            row[f"none_{g}"] = r.latency("none", g)
            for kind in ("freeze", "halve"):
                for p in r.pod:
                    row[f"{kind}_{p}_{g}"] = r.removed(p, g, kind)
        for g in GOALS:
            row[f"noise_{g}"] = r.noise(g)
            for kind in ("freeze", "halve"):
                row[f"flips_{kind}_{g}"] = r.flips(g, kind)
            row[f"worse_{g}"] = r.worse(role[EBPF[g]], g)
            for s in SCORES:
                row[f"regret_{s}_{g}"] = r.regret(role[s], g)
        for p in r.pod:
            row[f"cores_{p}"] = lab["contention_cores"][p]
            row[f"lost_halved_{p}"] = lab["contention_cores"][p] - r.cores(f"halve_{p}", p)
        for a in ACTIONS:
            row[f"own_limit_{a}"] = r.own_limit(a)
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


def complete(rows, settings):
    """Rows of the victims that have every run of these settings."""
    need = sum(2 if s == MAIN else 1 for s in settings)
    rows = [r for r in rows if r["setting"] in settings]
    have = {}
    for r in rows:
        have[r["victim"]] = have.get(r["victim"], 0) + 1
    return [r for r in rows if have[r["victim"]] == need]


def reading(x, alpha=0.05):
    """Direction only: what an interval says about a difference that a hypothesis predicts to be positive."""
    lo, hi = interval(x, alpha)
    return "as predicted" if lo > 0 else "the reverse" if hi < 0 else "inconclusive"


def size(x, unit, limit, alpha=0.05):
    """Size only: is the difference larger or smaller than a limit, whichever way it points? Log ratios take a limit in %."""
    lo, hi = interval(x, alpha)
    t = math.log(1 + limit) if unit == "log" else limit
    return "larger" if lo > t or hi < -t else "smaller" if -t < lo and hi < t else "unclear"


def parts(rows):
    """hypothesis -> its two parts, each with one value per victim and a p-value"""
    main_rows, full = complete(rows, [MAIN]), complete(rows, SETTINGS)
    out = {"H1": [], "H2": []}
    for g, name in (("p99", "p99: freezing burst is better"), ("mean", "mean: freezing short is better")):
        v = per_victim(main_rows, lambda r: mean(r[f"flips_freeze_{g}"]))
        out["H1"].append({"name": name, "unit": "log", "v": v, "goal": g})
    for g, a, b in (("mean", "share", "slices"), ("p99", "slices", "share")):
        v = per_victim(full, lambda r: gain(r, a, g) - gain(r, b, g))
        out["H2"].append({"name": f"{g}: {a} beats {b}", "unit": "points", "v": v})
    for q in out["H1"] + out["H2"]:
        x = list(q["v"].values())
        enough = len(x) >= MIN_VICTIMS
        q["p"] = ttest(x)[1] if enough else 1.0
        q["says"] = reading(x) if enough else f"inconclusive, only {len(x)} complete victims"
    return out


def decide(rows):
    """hypothesis -> {parts, p, outcome}. outcome: holds, contradicted (the reverse is shown), inconclusive, or not tested."""
    res = {h: {"parts": ps, "p": max(q["p"] for q in ps)} for h, ps in parts(rows).items()}
    for h, r in res.items():
        r["outcome"] = ("not tested, because H1 does not hold" if h == "H2" and res["H1"]["outcome"] != "holds"
                        else "holds" if r["p"] < 0.05 else "contradicted" if "the reverse" in [q["says"] for q in r["parts"]] else "inconclusive")
    return res


def randomisation(rows, goal, draws=9999):
    """p-value of H1's half from the random order of the actions alone, without assuming normal values. Block b of run 1 and its mirror
    image in run 2 were drawn together, so swapping the two pods swaps both. Exact if the two actions never differ in effect."""
    unit = {}
    for r in complete(rows, [MAIN]):
        f = r[f"flips_freeze_{goal}"]
        for b, x in enumerate(f if r["repeat"] == 1 else f[::-1]):
            unit.setdefault(r["victim"], {}).setdefault(b, []).append(x / 2)
    unit = [[sum(x) for x in u.values()] for u in unit.values()]
    if len(unit) < MIN_VICTIMS:
        return 1.0
    rng, sums = random.Random(1), lambda flip: [mean(-x if flip() else x for x in u) for u in unit]
    t = lambda v: mean(v) / max(stdev(v), 1e-12)
    seen = t(sums(lambda: False))
    return (1 + sum(t(sums(lambda: rng.random() < 0.5)) >= seen - 1e-12 for _ in range(draws))) / (draws + 1)


def without_ebpf(rows, goal):
    """Exploratory: latency removed by our score minus by the eBPF score, one value per victim, and where they named different pods."""
    full, a, b = complete(rows, SETTINGS), PROC[goal], EBPF[goal]
    diff = [(r["victim"], gain(r, a, goal) - gain(r, b, goal)) for r in full if r[f"names_{a}"] != r[f"names_{b}"]]
    where = {v: sum(x == v for x, _ in diff) for v in sorted({x for x, _ in diff})}
    return {"v": per_victim(full, lambda r: gain(r, a, goal) - gain(r, b, goal)), "runs": len(full), "differ": where,
            "worst": min([d for _, d in diff], default=0.0), "best": max([d for _, d in diff], default=0.0),
            "worse_pod": mean(per_victim(full, lambda r: r[f"worse_{goal}"]).values()) if full else 0.0}


def reversals(rows, kind="freeze"):
    """victim -> what its own 6 blocks in the main setting say about each half of the reversal, and about both."""
    out = {}
    for v in sorted({r["victim"] for r in complete(rows, [MAIN])}):
        x = {g: [b for r in rows if r["victim"] == v and r["setting"] == MAIN for b in r[f"flips_{kind}_{g}"]] for g in GOALS}
        m, p = {g: mean(x[g]) for g in GOALS}, {g: ttest(x[g])[1] for g in GOALS}
        out[v] = {**{g: (m[g], p[g]) for g in GOALS}, "both": "shown" if max(p.values()) < 0.05 else "same direction" if min(m.values()) > 0 else "no"}
    return out


def missing(rows, given_up=()):
    """What keeps the study from being complete, apart from cells given up after too many invalid runs."""
    lack, seen = [], {(r["victim"], r["setting"], r["repeat"]): r["deployment"] for r in rows}
    victims = {c[0] for c in [*seen, *given_up]}
    if len(victims) < VICTIMS:
        lack.append(f"{VICTIMS - len(victims)} victims")
    for v in sorted(victims):
        for s in SETTINGS:
            lack += [f"{v} {s} r{n}" for n in ((1, 2) if s == MAIN else (1,)) if (v, s, n) not in seen and (v, s, n) not in given_up]
        two = {seen.get((v, MAIN, n)) for n in (1, 2)} - {None}
        if (v, MAIN, 1) in seen and (v, MAIN, 2) in seen and two != {1, 2}:
            lack.append(f"{v}: main runs not on both deployments")
    if len(seen) < len(rows):
        lack.append("a cell was run twice")
    return lack


def better(row, goal, kind="freeze"):
    return max(("burst", "short"), key=lambda p: row[f"{kind}_{p}_{goal}"])


def accepts_both(row, goal, margin=1):
    """Would a check that only asks whether acting on a pod helped accept either pod? margin: how many times the noise."""
    return min(row[f"freeze_burst_{goal}"], row[f"freeze_short_{goal}"]) > margin * row[f"noise_{goal}"]


def show_p(p):
    return "p < 0.0001" if p < 1e-4 else f"p {p:.4f}"


def show(x, unit):
    return f"{x:+.3f}" if unit == "log" else f"{100 * x:+.1f}"


def report(rows, given_up=()):
    print("Hypotheses (one value per victim; H1 in log ratios, H2 in points of latency removed)")
    if given_up:
        print("  given up after 3 invalid runs: " + ", ".join(f"{v} {s} r{n}" for v, s, n in sorted(given_up)))
    titles = {"H1": "the best pod flips with the goal", "H2": "matching the score to the goal helps"}
    res = decide(rows)
    for h, r in res.items():
        print(f"  {h} {titles[h]}: {r['outcome'].upper()}")
        tested = not r["outcome"].startswith("not tested")
        for q in r["parts"]:
            x, u = list(q["v"].values()), q["unit"]
            if len(x) < MIN_VICTIMS:
                print(f"    {q['name']:<32}{q['says']}")
                continue
            lo, hi = interval(x, 0.05)
            drop = [mean(y for k, y in q["v"].items() if k != out) for out in q["v"]]
            print(f"    {q['name']:<32}{show(mean(x), u)}, 90% interval {show(lo, u)} to {show(hi, u)}: {q['says'] if tested else 'description only'}")
            print(f"    {'':<32}{show_p(q['p']) + ', ' if tested else ''}victims {show(min(x), u)} to {show(max(x), u)}, "
                  f"without any one {show(min(drop), u)} to {show(max(drop), u)}")
            told = [(size(x, u, m), f"{100 * m:.0f}{'%' if u == 'log' else ' points'}") for m in SIZES[u]]
            print(f"    {'':<32}size, not part of the test: " + ", ".join(f"{k} {'against' if k == 'unclear' else 'than'} {m}" for k, m in told))
            if h == "H1":
                print(f"    {'':<32}check, from the random order alone: {show_p(randomisation(rows, q['goal']))}")
    print("\nWithout eBPF (exploratory: an estimate, no conclusion that eBPF is or is not needed)")
    for g in GOALS:
        e = without_ebpf(rows, g)
        x = list(e["v"].values())
        if len(x) < MIN_VICTIMS:
            print(f"  {g}: only {len(x)} complete victims")
            continue
        lo, hi = interval(x, 0.05)
        print(f"  {g}: {PROC[g]} minus {EBPF[g]} {show(mean(x), 'points')} points, " + (f"90% interval {show(lo, 'points')} to {show(hi, 'points')}" if stdev(x) > 1e-12 else "no interval, the scores never differed")
              + f"; different pods in {sum(e['differ'].values())} of {e['runs']} runs"
              + (f" ({', '.join(f'{v} {n}' for v, n in e['differ'].items())}), from {show(e['worst'], 'points')} to {show(e['best'], 'points')} in a single run" if e["differ"] else "")
              + f"; always naming the worse pod would lose {100 * e['worse_pod']:.1f}")
    for kind in ("freeze", "halve"):
        rev = reversals(rows, kind)
        print(f"\nReversal within each victim, {kind}, from its own 6 blocks (log ratio, p; description, not a test of H1)")
        for v, x in rev.items():
            print(f"  {v:<24}" + "   ".join(f"{g} {x[g][0]:+.3f} ({'<0.001' if x[g][1] < 0.001 else format(x[g][1], '.3f')})" for g in GOALS) + f"   both: {x['both']}")
        n = [sum(x["both"] in k for x in rev.values()) for k in (("shown",), ("shown", "same direction"))]
        need = math.ceil(CONSISTENT * len(rev))
        print(f"  both halves shown in {n[0]} of {len(rev)} victims, in the predicted direction in {n[1]}"
              + (f"; the predefined 75% consistency threshold ({need} of {len(rev)}) is {'met' if n[1] >= need else 'not met'}" if kind == "freeze" and rev else ""))
        x = {g: list(per_victim(complete(rows, [MAIN]), lambda r: mean(r[f"flips_{kind}_{g}"])).values()) for g in GOALS}
        if kind == "halve" and len(x["p99"]) >= MIN_VICTIMS:
            says = {g: reading(x[g]) for g in GOALS}
            print("  halving, over all victims: " + "; ".join(f"{g} {mean(x[g]):+.3f}, 90% interval {interval(x[g], 0.05)[0]:+.3f} to {interval(x[g], 0.05)[1]:+.3f}: {says[g]}" for g in GOALS))
            print("  so claims may speak of " + ("acting on a pod" if set(says.values()) == {"as predicted"} else "freezing a pod only"))
    print("\nH1 by deployment (not tested): " + "; ".join(
        f"{d}: " + ", ".join(f"{g} {mean(mean(r[f'flips_freeze_{g}']) for r in rows if r['setting'] == MAIN and r['deployment'] == d):+.3f}" for g in GOALS)
        for d in sorted({r["deployment"] for r in rows if r["setting"] == MAIN}, key=str)))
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
    print("\nvictim stopped by its own CPU limit, ms per s (nothing is left out because of it: an action may cause it)")
    print(f"{'':<24}" + "".join(f"{a:>14}" for a in ACTIONS))
    for v in sorted({r["victim"] for r in rows}):
        print(f"{v:<24}" + "".join(f"{mean(r[f'own_limit_{a}'] for r in rows if r['victim'] == v):>14.1f}" for a in ACTIONS))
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
    v = int(victim[1:])
    phases = [{"phase": a, "block": b, "p99_ms": p99 * rng.uniform(0.97, 1.03), "p95_ms": p99 * 0.8, "mean_ms": m * rng.uniform(0.99, 1.01),
               "cores": {"cand-2": 0.23 * (0.5 if a == "halve_burst" else 0 if a == "freeze_burst" else 1),
                         "cand-1": 0.32 * (0.5 if a == "halve_short" else 0 if a == "freeze_short" else 1)}, "t0": 1025, "t1": 1030}
              for b in (1, 2, 3) for a, (p99, m) in latency.items()]
    with open(f"{d}/label.json", "w") as f:
        json.dump({"study": "action", "smoke": smoke, "registered": True, "amendment": 1, "deployment": 1 + (v + rep) % 2, "setting": setting, "victim": victim, "repeat": rep, **pods,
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
            return table(load(root)[0])
    flips, equal, capped = rows_of(1), rows_of(0), rows_of(1, throttled=0.9)
    report(flips)
    h, h0 = decide(flips), decide(equal)
    outcome = lambda rows: [x["outcome"].split(",")[0] for x in decide(rows).values()]
    r = flips[0]
    rng, hits = random.Random(5), 0
    for _ in range(2000):
        hits += ttest([rng.gauss(0, 1) for _ in range(8)])[1] < 0.05
    swapped = [{**x, **{f"flips_freeze_{g}": [-y for y in x[f"flips_freeze_{g}"]] for g in GOALS}} for x in flips]
    ebpf_wins = [{**x, "names_slices": "short", "names_share": "burst"} for x in flips]
    tiny = [0.01, -0.01] * 4
    lone = flips[0]["victim"]
    lost = [x for x in flips if not (x["victim"] == lone and x["setting"] == MAIN and x["repeat"] == 2)]
    two_gone = [x for x in lost if not (x["victim"] == "v1" and x["setting"] == MAIN and x["repeat"] == 1)]
    with tempfile.TemporaryDirectory() as root:
        for v in range(VICTIMS):
            fake(root, v, MAIN, f"v{v}", 1, random.Random(v), {"none": (10, 3), "none_grouped": (12, 3), "freeze_both": (3, 1),
                                                                "halve_burst": (1, 1), "halve_short": (1, 1)}, smoke=True)
        print()
        smoke_ok = gates(load(root)[0])
    checks = {
        "t distribution: 1.895 at 7 df is 0.05, 2.998 is 0.01": abs(t_sf(1.8946, 7) - 0.05) < 1e-4 and abs(t_sf(2.998, 7) - 0.01) < 1e-4
        and abs(t_sf(-1.8946, 7) - 0.95) < 1e-4,
        "the t-test errs in about 5% of cases without an effect": 0.035 < hits / 2000 < 0.065,
        "72 runs, nothing missing": len(flips) == 72 and not missing(flips),
        "a missing run is noticed": len(missing(flips[1:])) == 1,
        "a cell given up after 3 invalid runs does not block the analysis": not missing(lost, {(lone, MAIN, 2)}),
        "main runs of a victim on one deployment are noticed": len(missing([{**x, "deployment": 1} for x in flips])) == VICTIMS,
        "share names the short pod, slices the burst pod": all(x["names_share"] == "short" and x["names_slices"] == "burst" for x in flips),
        "all waits name the short pod, slow waits the burst pod": all(x["names_E1"] == "short" and x["names_E2"] == "burst" for x in flips),
        "latency removed is right": abs(mean(x["freeze_burst_p99"] for x in flips) - 0.5) < 0.01,
        "regret is near 0 for the best pod and right for the other": abs(mean(x["regret_slices_p99"] for x in flips)) < 0.01
        and abs(mean(x["regret_share_p99"] - (x["freeze_burst_p99"] - x["freeze_short_p99"]) for x in flips)) < 0.01,
        "both hypotheses hold when the best pod flips": [x["outcome"] for x in h.values()] == ["holds"] * 2,
        "without an effect H1 is inconclusive and testing stops": h0["H1"]["outcome"] == "inconclusive" and h0["H2"]["outcome"].startswith("not tested"),
        "a flip the other way contradicts H1": outcome(swapped)[0] == "contradicted",
        "always naming the wrong pod contradicts H2": outcome(ebpf_wins) == ["holds", "contradicted"],
        "eBPF: no difference if the scores agree, right size and place if not": (lambda a, b: a["differ"] == {} and set(a["v"].values()) == {0.0}
            and abs(mean(b["v"].values()) + 0.197) < 0.02 and set(b["differ"].values()) == {9})(without_ebpf(flips, "p99"), without_ebpf(ebpf_wins, "p99")),
        "size: +20% is larger than 15%, +-1% smaller than 5%, a wide interval unclear": size([math.log(1.2) + e for e in tiny], "log", 0.15) == "larger"
        and size(tiny, "log", 0.05) == "smaller" and size([10 * e + 0.05 for e in tiny], "log", 0.05) == "unclear",
        "size counts the reverse too, and says nothing about direction": size([-0.3 + e for e in tiny], "log", 0.10) == "larger",
        "random order alone: small p with the effect, large without": randomisation(flips, "p99", 999) == 0.001 and randomisation(equal, "p99", 999) > 0.05
        and randomisation(swapped, "p99", 999) > 0.9,
        "values without spread are never evidence": ttest([0.3] * 8)[1] == 1.0,
        "one lost main run drops that victim, two make H1 inconclusive": len(decide(lost)["H1"]["parts"][0]["v"]) == 7
        and outcome(lost)[0] == "holds" and outcome(two_gone)[0] == "inconclusive",
        "every victim shows the reversal when there is one, few without": all(x["both"] == "shown" for x in reversals(flips).values())
        and sum(x["both"] == "shown" for x in reversals(equal).values()) <= 1,
        "critical values: 1.895 and 2.365 at 7 df": abs(t_crit(0.05, 7) - 1.8946) < 1e-3 and abs(t_crit(0.025, 7) - 2.3646) < 1e-3,
        "settings are weighted equally": abs(per_victim([{"victim": 1, "setting": "a", "x": 1}, {"victim": 1, "setting": "a", "x": 1},
                                                         {"victim": 1, "setting": "b", "x": 4}], lambda q: q["x"])[1] - 2.5) < 1e-9,
        "a victim stopped by its own quota gives nobody, which removes nothing": all(x[f"names_{s}"] == NOBODY and gain(x, s, "p99") == 0
                                                                                   for x in capped for s in SCORES),
        "time stopped by the victim's own limit is right: 0 and 360 ms per s": r["own_limit_none"] == 0 and abs(capped[0]["own_limit_none"] - 360) < 1,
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
    runs, given_up = load(args.root)
    if not runs:
        sys.exit("no valid runs")
    if any(r.label["smoke"] != args.gates for r in runs):
        sys.exit("gate runs need --gates, and --gates needs gate runs: the two are never mixed")
    if args.gates:
        sys.exit(not gates(runs))
    rows = table(runs)
    lack = missing(rows, given_up) + ([] if all(r.label["registered"] and r.label.get("amendment") == 1 for r in runs) else ["not registered"])
    if lack:
        print(f"NOT A RESULT: {len(lack)} gaps, e.g. " + "; ".join(lack[:4]))
        if not args.unfinished:
            sys.exit("Nothing is shown before the study is complete, so that nobody can stop early on a good day (--unfinished overrides).")
    report(rows, given_up)
    if args.csv:
        with open(args.csv, "w", newline="") as f:
            w = csv.DictWriter(f, rows[0].keys())
            w.writeheader()
            w.writerows({k: " ".join(f"{y:.4f}" for y in x) if isinstance(x, list) else x for k, x in r.items()} for r in rows)


if __name__ == "__main__":
    main()
