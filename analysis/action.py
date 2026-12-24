#!/usr/bin/env python3
"""Analysis of the action study (results-aws-action/): does the best pod to act on depend on the latency goal?

Two pods slow the victim: "burst" runs 5 ms at a time, "short" runs in short slices. Every score sees only the
contention window (plus the healthy baseline for its abstention rule) and names a pod, or nobody:

  share    CPU use on the victim's CPU x priority                    slices   share x mean slice length (N3 of the pilot)
  E1, E2   the victim's waiting charged to whoever ran, all waits / waits over 1 ms (eBPF)       N1   rise of CPU use

Latency removed by an action = 1 - latency with it / latency with nothing done, from geometric means over the blocks
of a run. Naming nobody, or a pod that was not acted on, removes nothing.

  H1  freezing "burst" gives the lower p99 AND freezing "short" the lower mean, on average over the eight victims, main setting

H1 is the only hypothesis that is tested, by the method of Banerjee (1960) on the runs of each victim. H2 (matching the score to
the goal) and H3 (what is lost without eBPF) are exploratory: described, never decided. Whether an effect exists and whether it is
large enough to matter are reported separately. Rules and wording follow results-aws-action/PREREG.md as changed by AMENDMENT-1.md.

Usage: action.py <runs dir> [--csv FILE] [--unfinished]     action.py --gates <smoke dir>     action.py --selftest
"""
import argparse
import contextlib
import csv
import functools
import hashlib
import io
import json
import math
import os
import random
import sys
import tempfile
from statistics import mean, stdev, variance

import culprit as pilot

GOALS = {"p99": "p99_ms", "mean": "mean_ms"}
SCORES = ["share", "slices", "E1", "E2", "N1"]
ACTIONS = ["none", "freeze_burst", "freeze_short", "halve_burst", "halve_short"]
SHARE_FLOOR = 0.02  # cores
SIZES = (0.05, 0.10, 0.15)  # is the effect larger than this? The middle one is the main one
CONSISTENT = 0.75  # share of the victims that must point the predicted way in both halves of H1
ATTEMPTS = 3  # as in scripts/run_action.py
MAIN_RUNS, MIN_RUNS = 4, 3  # runs of a victim in the main setting, each on another machine. H1 needs all 32; with 3 a victim still enters the estimates
CONFIRM, CONTRADICT = 0.05, 0.025  # one-sided, per half of H1. Both halves must hold to confirm, either can contradict: hence half of 0.05
MAIN = "b15-s200-u32"
SETTINGS = [f"b{b}-s{s}-u{u}" for b in (15, 35) for s in (200, 1000) for u in (32, 20)]
VICTIMS = 8
# what a study run must have been made with; the defaults of scripts/run_action.py
PROTOCOL = {"seed": 20261223, "qps": 100, "baseline": 20, "contention": 45, "blocks": 3, "hold": 20, "between": 4, "cooldown": 10, "warm": 60, "warm_all": 600}
RULES = ["PREREG.md", "AMENDMENT-1.md", "loads.json"]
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
    lo, hi = 0.0, 1e6
    for _ in range(70):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if t_sf(mid, df) > alpha else (lo, mid)
    return hi


def interval(groups, alpha):
    """Banerjee (1960), Sankhya 22, equation 10: interval for the average of k means, alpha left out on each side. groups: one list of
    independent values per mean. With c = 1/k, the half-width is sqrt(sum t_i^2 c^2 s_i^2 / n_i), and t_i has n_i - 1 degrees of freedom.
    Covers at least 1 - 2 alpha for independent normal values, whatever the means and variances. With one group it is Student's interval."""
    m = mean(mean(x) for x in groups)
    half = math.sqrt(sum(t_crit(alpha, len(x) - 1) ** 2 * variance(x) / len(x) for x in groups)) / len(groups)
    return (m - half, m + half) if half > 1e-12 else (-math.inf, math.inf)  # values without any spread are never evidence


def p_value(groups):
    """Smallest one-sided alpha at which the interval lies above 0; 0.5 stands for 0.5 or more."""
    lo, hi = 1e-6, 0.5
    if interval(groups, hi - 1e-9)[0] <= 0:
        return hi
    for _ in range(40):
        mid = math.sqrt(lo * hi)
        lo, hi = (lo, mid) if interval(groups, mid)[0] > 0 else (mid, hi)
    return hi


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
    """Valid runs, the cells (victim, setting, repeat) given up after too many failed runs, and notes on everything left out.
    A part of the study counts from one machine only, the last one it was started on. If a cell has several valid runs there, the earliest counts."""
    labels, notes = [], []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if not os.path.isdir(d) or not any(os.path.exists(os.path.join(d, f)) for f in ("label.json", "threads.jsonl", "threads.err")):
            continue
        try:
            with open(os.path.join(d, "label.json")) as f:
                lab = json.load(f)
        except (OSError, ValueError):
            notes.append(f"{name}: no readable label, so it was cut off; does not count")
            continue
        if lab.get("study") != "action":
            sys.exit(f"{name} is not a run of the action study")
        labels.append((lab["t_baseline"] or 0, name, lab))
    runs, failed, seen = [], {}, {}
    machine = {lab.get("deployment"): lab.get("node") for _, _, lab in sorted(labels, key=lambda x: x[1])}  # names begin with the time
    for _, name, lab in sorted(labels, key=lambda x: x[:2]):
        cell = lab["victim"], lab["setting"], lab["repeat"]
        if lab.get("node") != machine[lab.get("deployment")]:
            notes.append(f"{name}: {'valid' if lab['valid'] else 'invalid'}, but on a machine that was replaced; its part was started again, so it does not count")
        elif not lab["valid"]:
            notes.append(f"{name}: invalid, {lab['invalid_reason']}")
            if not lab.get("interrupted", "interrupted" in lab["invalid_reason"]):
                failed[cell] = failed.get(cell, 0) + 1
        elif cell in seen:
            notes.append(f"{name}: a second valid run of this cell; the earlier one counts, {seen[cell]}")
        else:
            seen[cell] = name
            runs.append(Run(os.path.join(root, name)))
    return runs, {c for c, n in failed.items() if n >= ATTEMPTS and c not in seen}, notes


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


def in_force(root):
    """Has the author approved the amendment? Its status line says so."""
    try:
        with open(os.path.join(root, "AMENDMENT-1.md")) as f:
            return any(line.startswith("**Status: in force") for line in f)
    except OSError:
        return False


def irregular(runs, root):
    """Reasons why these runs are not a study, whatever they show."""
    out = [] if in_force(root) else ["the amendment is not in force"]
    now = {f: digest(os.path.join(root, f)) for f in RULES if os.path.exists(os.path.join(root, f))}
    nodes = {}
    for r in runs:
        lab = r.label
        if lab.get("rehearsal", True):
            out.append(f"{r.name}: a rehearsal")
        if lab.get("rules") != now or len(now) < len(RULES):
            out.append(f"{r.name}: made under other rules or loads than the files here")
        out += [f"{r.name}: {k} was {lab['settings'].get(k)}, not {v}" for k, v in PROTOCOL.items() if lab["settings"].get(k) != v]
        last = max(p["t1"] for p in lab["phases"]) - 5
        if not r.thr or not r.blame or min(r.thr[-1]["t"], r.blame[-1]["t"]) < last:
            out.append(f"{r.name}: its data end too early; copy the folder again")
        nodes.setdefault(lab.get("node"), set()).add(lab["deployment"])
    return out + [f"machine {n} was used for parts {sorted(d)}" for n, d in nodes.items() if len(d) > 1]


def remarks(runs):
    """Worth saying next to the result, without any effect on it."""
    off = [f"{r.name} {r.label['contention_cores']['short'] / r.label['target'] - 1:+.0%}" for r in runs if abs(r.label["contention_cores"]["short"] / r.label["target"] - 1) > 0.10]
    code = {json.dumps(r.label.get("code"), sort_keys=True) for r in runs}
    return ([f"short pod more than 10% off its CPU target (the run counts): {x}" for x in off]
            + ([f"the runner's code changed during the study: {len(code)} versions"] if len(code) > 1 else []))


def table(runs):
    rows = []
    for r in runs:
        lab, ans, cost = r.label, r.answers(), r.cost()
        row = {"run": r.name, "setting": lab["setting"], "victim": lab["victim"], "repeat": lab["repeat"], "deployment": lab.get("deployment"), "node": lab.get("node"), "t": lab["t_baseline"]}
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


def main_runs(rows, field):
    """victim -> value of each of its runs in the main setting, for victims with enough runs, no two on one machine"""
    out = {}
    for r in rows:
        if r["setting"] == MAIN:
            out.setdefault(r["victim"], {})[r["repeat"]] = (r["node"], mean(r[field]))
    return {v: [x for _, x in q.values()] for v, q in sorted(out.items()) if len(q) >= MIN_RUNS and len({n for n, _ in q.values()}) == len(q)}


def complete(rows):
    """Rows of the victims that have a run in every setting."""
    have = {}
    for r in rows:
        have.setdefault(r["victim"], set()).add(r["setting"])
    return [r for r in rows if len(have[r["victim"]]) == len(SETTINGS)]


def gaps(rows):
    """Why the main runs are not the complete matrix: 8 victims x 4 machines, one valid run each. Empty if they are."""
    m = [(r["victim"], r["node"]) for r in rows if r["setting"] == MAIN]
    victims, nodes, want = {v for v, _ in m}, {n for _, n in m}, VICTIMS * MAIN_RUNS
    if len(m) == len(set(m)) == want and (len(victims), len(nodes)) == (VICTIMS, MAIN_RUNS):
        return ""
    return f"{len(set(m))} of {want} main runs, {len(victims)} of {VICTIMS} victims, {len(nodes)} of {MAIN_RUNS} machines"


def reading(groups):
    """One test, direction only. "The reverse" needs the stricter level, because either half of H1 can lead to it."""
    return "as predicted" if interval(groups, CONFIRM)[0] > 0 else "the reverse" if interval(groups, CONTRADICT)[1] < 0 else "inconclusive"


def size(groups, limit, alpha=CONFIRM):
    """Size only: is the difference larger or smaller than a limit in %, whichever way it points? Values are log ratios."""
    lo, hi = interval(groups, alpha)
    t = math.log(1 + limit)
    return "larger" if lo > t or hi < -t else "smaller" if -t < lo and hi < t else "unclear"


HALVES = (("p99", "p99: freezing burst is better"), ("mean", "mean: freezing short is better"))


TESTS = ("Banerjee", "machine averages")


def decide(rows, kind="freeze"):
    """H1 -> {parts, outcome, lack}. A half counts only if Banerjee's test and the t-test on the machine averages say the same about it.
    outcome: holds (both halves as predicted), contradicted (both tests reverse the same half), inconclusive, or not evaluated (not all 32 main runs)."""
    lack, ps = gaps(rows), []
    for g, name in HALVES:
        q = {"goal": g, "name": name, "runs": main_runs(rows, f"flips_{kind}_{g}"), "machines": by_machine(rows, g, kind)}
        if not lack:
            q["tests"] = dict(zip(TESTS, (reading(list(q["runs"].values())), reading([list(q["machines"].values())]))))
            q["says"] = q["tests"][TESTS[0]] if len(set(q["tests"].values())) == 1 else "inconclusive"
        ps.append(q)
    says = [q.get("says") for q in ps]
    outcome = "not evaluated" if lack else "holds" if set(says) == {"as predicted"} else "contradicted" if "the reverse" in says else "inconclusive"
    return {"H1": {"parts": ps, "outcome": outcome, "lack": lack}}


def by_machine(rows, goal, kind="freeze"):
    """Every machine runs every victim once in the main setting, so its average over the victims is one value of the same quantity.
    Student's t on these few values allows the runs of a machine to have anything in common; it assumes independent, normal averages. Only victims that ran on all machines."""
    m = [r for r in rows if r["setting"] == MAIN]
    whole = {v for v in {r["victim"] for r in m} if len({r["node"] for r in m if r["victim"] == v}) == MAIN_RUNS}
    out = {}
    for r in m:
        if r["victim"] in whole:
            out.setdefault(r["node"], []).append(mean(r[f"flips_{kind}_{goal}"]))
    return {d: mean(x) for d, x in sorted(out.items(), key=lambda q: str(q[0]))}


def randomisation(rows, goal, draws=9999):
    """p-value of H1's half from the random order of the actions alone, without assuming normal values. Block b of an odd run and its mirror
    image in the next run were drawn together, so swapping the two pods swaps both. Exact if the two actions never differ in effect."""
    unit, use = {}, main_runs(rows, f"flips_freeze_{goal}")
    for r in rows:
        if r["setting"] == MAIN and r["victim"] in use:
            f, pair = r[f"flips_freeze_{goal}"], (r["repeat"] + 1) // 2
            for b, x in enumerate(f if r["repeat"] % 2 else f[::-1]):
                unit.setdefault(r["victim"], {}).setdefault((pair, b), []).append(x / len(f) / len(use[r["victim"]]))
    unit = [[sum(x) for x in u.values()] for u in unit.values()]
    rng, sums = random.Random(1), lambda flip: [sum(-x if flip() else x for x in u) for u in unit]
    t = lambda v: mean(v) / max(stdev(v), 1e-12)
    seen = t(sums(lambda: False))
    return (1 + sum(t(sums(lambda: rng.random() < 0.5)) >= seen - 1e-12 for _ in range(draws))) / (draws + 1)


def matching(rows):
    """Exploratory (H2): latency removed by the score matched to a goal minus by the other one, per goal and victim."""
    return {(g, a, b): per_victim(complete(rows), lambda r: gain(r, a, g) - gain(r, b, g)) for g, a, b in (("mean", "share", "slices"), ("p99", "slices", "share"))}


def without_ebpf(rows, goal):
    """Exploratory (H3): latency removed by our score minus by the eBPF score, one value per victim, and where they named different pods."""
    full, a, b = complete(rows), PROC[goal], EBPF[goal]
    diff = [(r["victim"], gain(r, a, goal) - gain(r, b, goal)) for r in full if r[f"names_{a}"] != r[f"names_{b}"]]
    where = {v: sum(x == v for x, _ in diff) for v in sorted({x for x, _ in diff})}
    return {"v": per_victim(full, lambda r: gain(r, a, goal) - gain(r, b, goal)), "runs": len(full), "differ": where,
            "worst": min([d for _, d in diff], default=0.0), "best": max([d for _, d in diff], default=0.0),
            "worse_pod": mean(per_victim(full, lambda r: r[f"worse_{goal}"]).values()) if full else 0.0}


def reversals(rows, kind="freeze"):
    """victim -> what its own runs in the main setting say about each half of the reversal, and about both."""
    x = {g: main_runs(rows, f"flips_{kind}_{g}") for g in GOALS}
    out = {}
    for v in x["p99"]:
        m, p = {g: mean(x[g][v]) for g in GOALS}, {g: ttest(x[g][v])[1] for g in GOALS}
        out[v] = {**{g: (m[g], p[g]) for g in GOALS}, "both": "shown" if max(p.values()) < 0.05 else "same direction" if min(m.values()) > 0 else "no"}
    return out


def drift(rows, goal):
    """Does H1's value of a main run, less its victim's average, change with the time since its machine started? Correlation, for the reader."""
    first, use = {}, main_runs(rows, f"flips_freeze_{goal}")
    for r in rows:
        first[r["node"]] = min(first.get(r["node"], math.inf), r["t"])
    x = [(r["t"] - first[r["node"]], mean(r[f"flips_freeze_{goal}"]) - mean(use[r["victim"]])) for r in rows if r["setting"] == MAIN and r["victim"] in use]
    return pilot.corr(*zip(*x)) if x else 0.0


def missing(rows, given_up=()):
    """What keeps the study from being complete, apart from cells given up after too many failed runs."""
    lack, seen = [], {(r["victim"], r["setting"], r["repeat"]) for r in rows}
    victims = {c[0] for c in [*seen, *given_up]}
    if len(victims) < VICTIMS:
        lack.append(f"{VICTIMS - len(victims)} victims")
    for v in sorted(victims):
        lack += [f"{v} {s} r{n}" for s in SETTINGS for n in range(1, (MAIN_RUNS if s == MAIN else 1) + 1) if not {(v, s, n)} & {*seen, *given_up}]
        nodes = [r["node"] for r in rows if r["victim"] == v and r["setting"] == MAIN]
        if len(set(nodes)) < len(nodes):
            lack.append(f"{v}: two main runs on one machine")
    if len(seen) < len(rows):
        lack.append("a cell was counted twice")
    return lack


def better(row, goal, kind="freeze"):
    return max(("burst", "short"), key=lambda p: row[f"{kind}_{p}_{goal}"])


def accepts_both(row, goal, margin=1):
    """Would a check that only asks whether acting on a pod helped accept either pod? margin: how many times the noise."""
    return min(row[f"freeze_burst_{goal}"], row[f"freeze_short_{goal}"]) > margin * row[f"noise_{goal}"]


def show_p(p):
    return "p < 0.0001" if p < 1e-4 else "p 0.5 or more" if p >= 0.5 else f"p {p:.4f}"


def incomplete(rows, h1):
    """What may be said about H1 without all 32 main runs: estimates, no test and no word on whether H1 holds."""
    print(f"  The main matrix is not complete ({h1['lack']}), so the confirmatory analysis is not done. Estimates only:")
    for q in h1["parts"]:
        x = q["runs"]
        few = sorted({r["victim"] for r in rows if r["setting"] == MAIN} - set(x))
        print(f"    {q['name']}: " + (f"{mean(map(mean, x.values())):+.3f} on average over {len(x)} victims with {MIN_RUNS} or {MAIN_RUNS} runs, 90% interval {{:+.3f}} to {{:+.3f}}".format(*interval(list(x.values()), CONFIRM)) if x else "no victim has enough runs"))
        print("      runs per victim: " + ", ".join(f"{v} {len(y)}" for v, y in x.items()) + (f"; left out: {', '.join(few)}" if few else ""))
        print("      machine averages, victims that ran on all machines: " + (", ".join(f"{y:+.3f}" for y in q["machines"].values()) or "none"))


def report(rows, given_up=(), notes=()):
    if notes:
        print(f"Kept but not part of the result, or worth knowing ({len(notes)}):")
        for x in notes:
            print("  " + x)
        print()
    if given_up:
        print("given up after 3 failed runs: " + ", ".join(f"{v} {s} r{n}" for v, s, n in sorted(given_up)) + "\n")
    h1 = decide(rows)["H1"]
    print("H1, the only hypothesis tested: the best pod flips with the goal, on average over the victims (log ratios, positive as predicted)")
    print(f"  H1: {h1['outcome'].upper()}")
    if h1["lack"]:
        incomplete(rows, h1)
    for q in h1["parts"] if not h1["lack"] else ():
        g, x, d = q["goal"], list(q["runs"].values()), list(q["machines"].values())
        v = {k: mean(y) for k, y in q["runs"].items()}
        drop = [mean(y for k, y in v.items() if k != out) for out in v]
        print(f"    {q['name']}: {q['says']}" + ("" if len(set(q["tests"].values())) == 1 else ", because the two tests disagree"))
        for test, y in zip(TESTS, (x, [d])):
            (lo, hi), far = interval(y, CONFIRM), interval(y, CONTRADICT)[1]
            print(f"      {test:<18}{mean(map(mean, y)):+.3f}, 90% interval {lo:+.3f} to {hi:+.3f}, {show_p(p_value(y))}; 95% interval, for the reverse, up to {far:+.3f}: {q['tests'][test]}")
        print("      each machine      " + ", ".join(f"{y:+.3f}" for y in d))
        print(f"      victims           {min(v.values()):+.3f} to {max(v.values()):+.3f}, average without any one {min(drop):+.3f} to {max(drop):+.3f}")
        print("      not part of the decision:")
        print("        size: " + ", ".join(f"{k} {'against' if k == 'unclear' else 'than'} {100 * m:.0f}%" for m in SIZES for k in [size(x, m)]))
        print(f"        from the random order alone: {show_p(randomisation(rows, g))}")
        print(f"        registered t-test: {show_p(ttest(list(v.values()))[1])}. Small only means: not all effects are zero or negative")
        print(f"        correlation with the time since the machine started: {drift(rows, g):+.2f}")
    print("\nH2, exploratory: does matching the score to the goal help? Points of latency removed, no test")
    for (g, a, b), v in matching(rows).items():
        if v:
            print(f"  {g}: {a} minus {b} {100 * mean(v.values()):+.1f} on average, more than 0 in {sum(x > 0 for x in v.values())} of {len(v)} victims: " + ", ".join(f"{k} {100 * x:+.1f}" for k, x in v.items()))
    print("\nH3, exploratory: without eBPF. An estimate, no conclusion that eBPF is or is not needed")
    for g in GOALS:
        e = without_ebpf(rows, g)
        if e["v"]:
            print(f"  {g}: {PROC[g]} minus {EBPF[g]} {100 * mean(e['v'].values()):+.1f} points on average, victims {100 * min(e['v'].values()):+.1f} to {100 * max(e['v'].values()):+.1f}"
                  + f"; different pods in {sum(e['differ'].values())} of {e['runs']} runs"
                  + (f" ({', '.join(f'{v} {n}' for v, n in e['differ'].items())}), from {100 * e['worst']:+.1f} to {100 * e['best']:+.1f} in a single run" if e["differ"] else "")
                  + f"; always naming the worse pod would lose {100 * e['worse_pod']:.1f}")
    for kind in ("freeze", "halve"):
        rev = reversals(rows, kind)
        print(f"\nReversal within each victim, {kind}, from its own runs (log ratio, p; description, not a test of H1)")
        for v, x in rev.items():
            print(f"  {v:<24}" + "   ".join(f"{g} {x[g][0]:+.3f} ({'<0.001' if x[g][1] < 0.001 else format(x[g][1], '.3f')})" for g in GOALS) + f"   both: {x['both']}")
        n = [sum(x["both"] in k for x in rev.values()) for k in (("shown",), ("shown", "same direction"))]
        need = math.ceil(CONSISTENT * VICTIMS)
        print(f"  both halves shown in {n[0]} of {len(rev)} victims, in the predicted direction in {n[1]}"
              + (f"; the predefined 75% consistency threshold ({need} of {VICTIMS}) is {'met' if n[1] >= need else 'not met'}" if kind == "freeze" and not h1["lack"] else ""))
    halved = decide(rows, "halve")["H1"]
    if not halved["lack"]:
        print("  halving, over all victims, by the rule of H1: " + "; ".join(f"{q['goal']} {mean(q['machines'].values()):+.3f}, {q['says']}" for q in halved["parts"]))
        print("  so claims may speak of " + ("acting on a pod" if halved["outcome"] == "holds" else "freezing a pod only"))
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

def fake(root, i, setting, victim, rep, rng, latency, smoke=False, short_ms=0.2, throttled=0.0, rules=None):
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
        json.dump({"study": "action", "smoke": smoke, "rehearsal": False, "rules": rules or {}, "node": f"m{(v + rep) % 4}", "deployment": 1 + (v + rep) % 4, "setting": setting, "victim": victim, "repeat": rep, **pods,
                   "target": 0.32, "t_baseline": 1000, "t_inject": 1020, "t_diag_end": 1065, "settings": PROTOCOL,
                   "slots": {"2": victim, "3": "cand-2", "4": "cand-1", "5": "web"}, "priority": {"cand-1": 1.0, "cand-2": 1.0, "web": 1.0},
                   "contention_cores": {"burst": 0.23, "short": 0.32}, "phases": phases, "valid": True, "invalid_reason": ""}, f)


def study(root, effect, seed=1, **kw):
    """A complete synthetic study. effect: 1 = the best pod flips with the goal, 0 = the two pods are equal."""
    rng, i = random.Random(seed), 0
    for v in range(VICTIMS):
        tilt = rng.uniform(0.7, 1.3) * effect
        for s in SETTINGS:
            for rep in range(1, (MAIN_RUNS if s == MAIN else 1) + 1):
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
    outcome = lambda rows: decide(rows)["H1"]["outcome"]
    r = flips[0]
    rng, hits, one = random.Random(5), 0, 0
    for _ in range(4000):
        x = [[rng.gauss(m, s) for _ in range(4)] for m, s in zip([1] * 7 + [-7], [1] * 7 + [5])]
        hits += interval(x, CONFIRM)[0] > 0
        one += interval([[rng.gauss(0, 1) for _ in range(4)]], CONFIRM)[0] > 0
    turn = lambda rows, goals: [{**x, **{f"flips_freeze_{g}": [-y for y in x[f"flips_freeze_{g}"]] for g in goals}} for x in rows]
    is_main = lambda x, v, reps: x["victim"] == v and x["setting"] == MAIN and x["repeat"] in reps
    drop = lambda rows, v, reps: [x for x in rows if not is_main(x, v, reps)]
    swapped, half_swapped = turn(flips, GOALS), turn(flips, ["mean"])
    ebpf_wins = [{**x, "names_slices": "short", "names_share": "burst"} for x in flips]
    tiny = [[0.01, -0.01, 0.01, -0.01]] * 8
    by_hand = [[1.0, 2.0, 4.0], [0.0, 1.0, 1.0, 3.0]]  # variances 7/3 and 19/12
    hand = math.sqrt(2.919986 ** 2 * (7 / 3) / 3 + 2.353363 ** 2 * (19 / 12) / 4) / 2
    shift = lambda e: [[x + e for x in y] for y in tiny]
    # an effect between the two levels: the upper end is below 0 at one-sided 0.05 but not at 0.025
    edge = [[-0.0125 + 0.01 * k for k in (-1, 1, -1, 1)]] + [[-0.0125, -0.0125 + 1e-9] * 2] * 7
    edge = [[x + 0.0125 - 0.0125 / 7.0 for x in y] for y in edge]
    with tempfile.TemporaryDirectory() as root:
        for v in range(VICTIMS):
            fake(root, v, MAIN, f"v{v}", 1, random.Random(v), {"none": (10, 3), "none_grouped": (12, 3), "freeze_both": (3, 1),
                                                                "halve_burst": (1, 1), "halve_short": (1, 1)}, smoke=True)
        print()
        smoke_ok = gates(load(root)[0])
    with tempfile.TemporaryDirectory() as root:
        for f in RULES:
            with open(f"{root}/{f}", "w") as g:
                g.write("**Status: in force\n")
        rules, lat = {f: digest(f"{root}/{f}") for f in RULES}, {a: (5, 2) for a in ACTIONS}
        relabel = lambda name, **kw: (lambda lab: open(f"{root}/{name}/label.json", "w").write(json.dumps({**lab, **kw})))(json.load(open(f"{root}/{name}/label.json")))
        name = lambda i, rep: f"t{i:03d}_{MAIN}_v0_r{rep}"
        for i, rep in enumerate((1, 1, 2, 2, 2, 3, 4)):
            fake(root, i, MAIN, "v0", rep, random.Random(i), lat, rules=rules)
        relabel(name(0, 1), t_baseline=1000.5)  # the copy, t001, is the earlier run
        clean = irregular(load(root)[0], root)
        for i in (2, 3, 4):
            relabel(name(i, 2), valid=False, invalid_reason="test")
        fake(root, 9, MAIN, "v0", 9, random.Random(1), lat, rules=rules)
        open(f"{root}/{name(9, 9)}/label.json", "w").write('{"study": "act')
        relabel(name(5, 3), valid=False, invalid_reason="interrupted", interrupted=True)
        loaded, gone, notes = load(root)
        relabel(name(6, 4), settings={**PROTOCOL, "hold": 5}, rules={}, node="m1", contention_cores={"burst": 0.23, "short": 0.25})
        odd, said = irregular(load(root)[0], root), remarks(load(root)[0])
        open(f"{root}/AMENDMENT-1.md", "w").write("**Status: draft\n")
        draft = irregular(load(root)[0], root)
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
        f.write('{"t": 1}\n{"t": 2{"t": 3}\n{"t": 4}\n{"t": 5')
        f.flush()
        broken_lines = [x["t"] for x in pilot.jsonl(f.name)]
    # every run of one machine shifted alike: the average over the victims stays clear, the machines disagree
    off = {n: e for n, e in zip(sorted({x["node"] for x in flips}), (0.9, 0.0, 0.0, 0.0))}
    level = lambda f: [{**x, "flips_freeze_p99": [f(x)] * 3} for x in flips]
    shaken = level(lambda x: 0.06 + off[x["node"]] + 0.001 * x["repeat"])
    # runs of a victim far apart, but every machine has the same average: v0 to v3 against v4 to v7
    column = {n: i for i, n in enumerate(sorted(off))}
    uneven = level(lambda x: 0.1 + (1 if x["victim"] < "v4" else -1) * (column[x["node"]] - 1.5) + 0.001 * column[x["node"]])
    crossed = [{**x, "flips_freeze_p99": [-y for y in x["flips_freeze_p99"]], "flips_freeze_mean": [-y for y in z["flips_freeze_p99"]]} for x, z in zip(shaken, uneven)]
    tests = lambda rows: list(decide(rows)["H1"]["parts"][0]["tests"].values())
    with tempfile.TemporaryDirectory() as root:  # four failed or valid runs on a lost machine, then the part again on a new one
        for i in range(6):
            fake(root, i, MAIN, "v0", 1, random.Random(i), lat)
            if i < 3:
                relabel(f"t{i:03d}_{MAIN}_v0_r1", valid=False, invalid_reason="test")
        relabel(f"t005_{MAIN}_v0_r1", node="new")
        moved, gone_moved, notes_moved = load(root)
    text = io.StringIO()
    with contextlib.redirect_stdout(text):
        report(drop(flips, "v0", [2]), {("v0", MAIN, 2)})
    partial = text.getvalue()
    checks = {
        "broken lines in the data are skipped, not fatal": broken_lines == [1, 4],
        "t distribution: 1.895 at 7 df is 0.05, 2.998 is 0.01": abs(t_sf(1.8946, 7) - 0.05) < 1e-4 and abs(t_sf(2.998, 7) - 0.01) < 1e-4
        and abs(t_sf(-1.8946, 7) - 0.95) < 1e-4,
        "critical values at 1, 2, 3 df as in printed tables: 6.314, 2.920, 2.353 and 12.706, 4.303, 3.182": all(
            abs(t_crit(a, df) - x) < 6e-4 for a, row in ((0.05, (6.314, 2.920, 2.353)), (0.025, (12.706, 4.303, 3.182))) for df, x in enumerate(row, 1)),
        "Banerjee's interval, two groups of 3 and 4 runs, worked out by hand": abs(interval(by_hand, 0.05)[0] - (mean([7 / 3, 1.25]) - hand)) < 1e-4
        and abs(interval(by_hand, 0.05)[1] - (mean([7 / 3, 1.25]) + hand)) < 1e-4,
        "with one group it is Student's t: about 5% errors": 0.04 < one / 4000 < 0.06,
        "the counterexample to the registered t-test: at most 5% errors": hits / 4000 < 0.05,
        "the p-value agrees with the interval": all((p_value(x) < 0.05) == (interval(x, 0.05)[0] > 0) for x in (shift(0.002), shift(0.004), shift(0.02), shift(-0.02), tiny)),
        f"88 runs, nothing missing": len(flips) == 88 and not missing(flips),
        "a missing run is noticed": len(missing(flips[1:])) == 1,
        "a cell given up after 3 failed runs does not block the analysis": not missing(drop(flips, "v0", [2]), {("v0", MAIN, 2)}),
        "two main runs of a victim on one machine are noticed, and the victim does not count": len(missing([{**x, "node": "m0"} for x in flips])) == VICTIMS
        and not main_runs([{**x, "node": "m0"} for x in flips], "flips_freeze_p99"),
        "share names the short pod, slices the burst pod": all(x["names_share"] == "short" and x["names_slices"] == "burst" for x in flips),
        "all waits name the short pod, slow waits the burst pod": all(x["names_E1"] == "short" and x["names_E2"] == "burst" for x in flips),
        "latency removed is right": abs(mean(x["freeze_burst_p99"] for x in flips) - 0.5) < 0.01,
        "regret is near 0 for the best pod and right for the other": abs(mean(x["regret_slices_p99"] for x in flips)) < 0.01
        and abs(mean(x["regret_share_p99"] - (x["freeze_burst_p99"] - x["freeze_short_p99"]) for x in flips)) < 0.01,
        "H1 holds when the best pod flips, inconclusive without an effect": outcome(flips) == "holds" and outcome(equal) == "inconclusive",
        "a flip the other way contradicts H1, and so does one half alone": outcome(swapped) == outcome(half_swapped) == "contradicted",
        "the reverse needs 0.025, not 0.05": interval(edge, 0.05)[1] < 0 < interval(edge, 0.025)[1] and reading(edge) == "inconclusive"
        and reading([[-x for x in y] for y in edge]) == "as predicted",
        "values without spread are never evidence": reading([[0.3] * 4] * 8) == "inconclusive" and ttest([0.3] * 8)[1] == 1.0,
        "H1 is not evaluated without all 32 main runs, however clear the rest": {outcome(x) for x in (drop(flips, "v0", [2]), drop(swapped, "v0", [2]),
            [x for x in flips if x["victim"] != "v0"], [{**x, "node": "m9"} if is_main(x, "v0", [2]) else x for x in flips], flips + flips[:1] * 5)} == {"not evaluated"},
        "for the estimates 3 runs of a victim are enough, 2 are not": len(main_runs(drop(flips, "v0", [2]), "flips_freeze_p99")) == 8
        and len(main_runs(drop(flips, "v0", [2, 3]), "flips_freeze_p99")) == 7,
        "an incomplete matrix gives estimates, but no p-value and no verdict": "NOT EVALUATED" in partial and "Estimates only" in partial
        and not any(x in partial.split("H2, exploratory")[0] for x in ("p <", "p 0", "as predicted:", "HOLDS", "INCONCLUSIVE", "CONTRADICTED", "threshold")) and "claims may speak" not in partial,
        "machine averages: 4 machines, right average, only victims that ran on all": (lambda d, e: len(d) == 4 and abs(mean(d.values()) - mean(map(mean, main_runs(flips, "flips_freeze_p99").values()))) < 1e-9
            and abs(mean(e.values()) - mean(mean(x) for v, x in main_runs(flips, "flips_freeze_p99").items() if v != "v0")) < 1e-9)(by_machine(flips, "p99"), by_machine(drop(flips, "v0", [2]), "p99")),
        "both tests must confirm: one machine off, and Banerjee alone is not enough": tests(shaken) == ["as predicted", "inconclusive"] and outcome(shaken) == "inconclusive",
        "both tests must confirm: unequal victims, and the machine averages alone are not enough": tests(uneven) == ["inconclusive", "as predicted"] and outcome(uneven) == "inconclusive",
        "both tests must show a reversal too": tests(turn(shaken, ["p99"])) == ["the reverse", "inconclusive"] and outcome(turn(shaken, ["p99"])) == "inconclusive",
        "contradicted needs both tests to reverse the same half: Banerjee p99 and the machines the mean is inconclusive": [list(q["tests"].values()) for q in decide(crossed)["H1"]["parts"]]
        == [["the reverse", "inconclusive"], ["inconclusive", "the reverse"]] and outcome(crossed) == "inconclusive",
        "runs of a replaced machine are kept and named, and do not count": [(x.name, x.label["node"]) for x in moved] == [("t005_" + MAIN + "_v0_r1", "new")] and gone_moved == set()
        and sum("was replaced" in x for x in notes_moved) == 5,
        "H2 is described, right in both directions": min(min(v.values()) for v in matching(flips).values()) > 0 > max(max(v.values()) for v in matching(ebpf_wins).values()),
        "eBPF: no difference if the scores agree, right size and place if not": (lambda a, b: a["differ"] == {} and set(a["v"].values()) == {0.0}
            and abs(mean(b["v"].values()) + 0.197) < 0.02 and set(b["differ"].values()) == {11})(without_ebpf(flips, "p99"), without_ebpf(ebpf_wins, "p99")),
        "size: +20% is larger than 15%, +-1% smaller than 5%, a wide interval unclear": size(shift(math.log(1.2)), 0.15) == "larger"
        and size(tiny, 0.05) == "smaller" and size([[0.05 + 40 * x for x in y] for y in tiny], 0.05) == "unclear",
        "size counts the reverse too, and says nothing about direction": size(shift(-0.3), 0.10) == "larger",
        "random order alone: small p with the effect, large without": randomisation(flips, "p99", 999) == 0.001 and randomisation(equal, "p99", 999) > 0.05
        and randomisation(swapped, "p99", 999) > 0.9,
        "every victim shows the reversal when there is one, few without": all(x["both"] == "shown" for x in reversals(flips).values())
        and sum(x["both"] == "shown" for x in reversals(equal).values()) <= 1,
        "settings are weighted equally": abs(per_victim([{"victim": 1, "setting": "a", "x": 1}, {"victim": 1, "setting": "a", "x": 1},
                                                         {"victim": 1, "setting": "b", "x": 4}], lambda q: q["x"])[1] - 2.5) < 1e-9,
        "a victim stopped by its own quota gives nobody, which removes nothing": all(x[f"names_{s}"] == NOBODY and gain(x, s, "p99") == 0
                                                                                   for x in capped for s in SCORES),
        "time stopped by the victim's own limit is right: 0 and 360 ms per s": r["own_limit_none"] == 0 and abs(capped[0]["own_limit_none"] - 360) < 1,
        "a gain within the noise does not count as help": accepts_both({"freeze_burst_p99": 0.5, "freeze_short_p99": 0.1, "noise_p99": 0.05}, "p99")
        and not accepts_both({"freeze_burst_p99": 0.5, "freeze_short_p99": 0.1, "noise_p99": 0.12}, "p99"),
        "halving loses half the CPU": abs(r["lost_halved_short"] - 0.16) < 1e-9,
        "gates pass on a healthy smoke set": smoke_ok,
        "of two valid runs of a cell the earlier one counts, and the other is named": [x.name for x in loaded if x.label["repeat"] == 1] == [name(1, 1)] and any(name(0, 1) in x for x in notes),
        "3 failed runs give a cell up; an interrupted or cut-off one is kept but not counted": gone == {("v0", MAIN, 2)} and len(notes) == 6,
        "clean runs under rules in force are a study": clean == [],
        "another protocol, other rules and a machine used for two parts are refused": sum("hold was 5" in x for x in odd) == sum("other rules" in x for x in odd) == sum("was used for parts" in x for x in odd) == 1,
        "a load off its target is reported": sum("off its CPU target" in x for x in said) == 1,
        "an amendment that is not in force is refused": "the amendment is not in force" in draft,
    }
    print()
    for k, v in checks.items():
        print("ok  " if v else "FAIL", k)
    print(f"{sum(checks.values())} of {len(checks)} checks ok")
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
    runs, given_up, notes = load(args.root)
    if not runs:
        sys.exit("no valid runs")
    if any(r.label["smoke"] != args.gates for r in runs):
        sys.exit("gate runs need --gates, and --gates needs gate runs: the two are never mixed")
    if args.gates:
        sys.exit(not gates(runs))
    lack = irregular(runs, args.root)
    if not lack or args.unfinished:
        rows = table(runs)
        lack += missing(rows, given_up)
    if lack:
        print(f"NOT A RESULT: {len(lack)} problems, e.g. " + "; ".join(lack[:4]))
        if not args.unfinished:
            sys.exit("Nothing is shown before the study is complete, so that nobody can stop early on a good day (--unfinished overrides).")
    report(rows, given_up, notes + remarks(runs))
    if args.csv:
        with open(args.csv, "w", newline="") as f:
            w = csv.DictWriter(f, rows[0].keys())
            w.writeheader()
            w.writerows({k: " ".join(f"{y:.4f}" for y in x) if isinstance(x, list) else x for k, x in r.items()} for r in rows)


if __name__ == "__main__":
    main()
