#!/usr/bin/env python3
"""FROZEN COPY as of draft 2 (commit de94926); output in validation-draft-2.txt.

Error rates and power of the amended tests (AMENDMENT-1.md), by running decide() of analysis/action.py on simulated studies.

  python3 results-aws-action/history/validate_draft2.py [studies per case]   (default 4000, about half a minute)

No study data. Cases at a boundary are the worst ones in which a hypothesis is still false: there it may "hold" in at most 5% of
studies. Noise and variation between victims come from the gate runs and the pilot, as in audit.py.
"""
import math
import os
import random
import sys
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import action_draft2  # noqa: E402
sys.modules["action"] = action_draft2
import audit  # noqa: E402  also sets the paths and loads the pilot's runs
import action  # noqa: E402

VICTIM_SD = {"p99": 0.186, "mean": 0.087}  # between victims, log ratio
BLOCK_SD = {"p99": 0.119, "mean": 0.074}  # one reading, log
PILOT = {"p99": 0.361, "mean": 0.146}  # the pilot's effect in the D setting


def study(rng, h1, runs, skew=0):
    """72 rows as table() makes them. h1: goal -> true log ratio. runs(rng) -> f(v, s) -> gaps and names of one run.
    A gap is the latency removed by freezing burst minus short (p99) or short minus burst (mean)."""
    rows, one = [], runs(rng)
    noise = lambda sd: skew * sd * (rng.expovariate(1) - 1) if skew else rng.gauss(0, sd)
    for v in range(8):
        true = {g: h1[g] + noise(VICTIM_SD[g]) for g in h1}
        for i, s in enumerate(action.SETTINGS):
            for rep in (1, 2) if s == action.MAIN else (1,):
                gap, names = one(v, i)
                r = {"victim": f"v{v}", "setting": s, "repeat": rep, "deployment": rep}
                r.update({f"names_{k}": x for k, x in names.items()})
                r["freeze_short_p99"], r["freeze_burst_p99"] = 0.3, 0.3 + gap["p99"]
                r["freeze_burst_mean"], r["freeze_short_mean"] = 0.3, 0.3 + gap["mean"]
                for g in h1:
                    r[f"flips_freeze_{g}"] = [true[g] + rng.gauss(0, BLOCK_SD[g] * math.sqrt(2)) for _ in range(3)]
                rows.append(r)
    return rows


def world(p99=0.20, mean=0.20, h2_null=False):
    """Runs in which slices names burst and share names short. h2_null: burst and short are equally good at p99 on average, better in turn
    from setting to setting, so that matching gains nothing there."""
    def start(rng):
        tilt = [rng.gauss(0, 0.04) for _ in range(8)]

        def one(v, i):
            gap = {"p99": p99 + tilt[v] + rng.gauss(0, 0.05), "mean": mean + rng.gauss(0, 0.03)}
            if h2_null:
                gap["p99"] = (0.15 if i % 2 else -0.15) + tilt[v] + rng.gauss(0, 0.05)
            return gap, {"slices": "burst", "share": "short", "E2": "burst", "E1": "short"}
        return one
    return start


def pilot(mode):
    """Runs drawn from the pilot, as in audit.py. A, B: how the unmeasured 1 ms settings behave."""
    def start(rng):
        who = [rng.choice(audit.VV) for _ in range(8)]

        def one(v, i):
            r = audit.cell(rng, audit.S[i], who[v], mode)
            return ({"p99": r["burst_p99"] - r["short_p99"], "mean": r["short_mean"] - r["burst_mean"]}, {k: r[k] for k in ("slices", "share", "E1", "E2")})
        return one
    return start


NONE, REAL, HALF = {"p99": 0, "mean": 0}, PILOT, {g: x / 2 for g, x in PILOT.items()}
SURE = {"p99": 1.5, "mean": 1.0}  # H1 always holds, so that all the error left is that of H2
# name, H1's true effect, runs, skew between victims, hypotheses that are FALSE in this case
CASES = [
    ("nothing is real", NONE, world(p99=0, mean=0), 0, "H1 H2"),
    ("only the p99 half of H1 is real", {"p99": 1.5, "mean": 0}, world(), 0, "H1"),
    ("only the mean half of H1 is real", {"p99": 0, "mean": 1.0}, world(), 0, "H1"),
    ("H1 half real, H2 at the boundary", {"p99": 1.5, "mean": 0}, world(h2_null=True), 0, "H1 H2"),
    ("H1 real, H2 at the boundary", SURE, world(h2_null=True), 0, "H2"),
    ("H1 reversed, pilot-sized", {g: -x for g, x in PILOT.items()}, pilot("A"), 0, "H1"),
    ("like the pilot, scenario A", REAL, pilot("A"), 0, "-"),
    ("like the pilot, scenario B", REAL, pilot("B"), 0, "-"),
    ("three quarters of the pilot's effect, A", {g: 0.75 * x for g, x in PILOT.items()}, pilot("A"), 0, "-"),
    ("half the pilot's effect, A", HALF, pilot("A"), 0, "-"),
    ("a quarter of the pilot's effect, A", {g: x / 4 for g, x in PILOT.items()}, pilot("A"), 0, "-"),
    ("a population with a few services far above", {"p99": 0, "mean": 1.0}, world(), 1, "H1"),
    ("a population with a few services far below", {"p99": 0, "mean": 1.0}, world(), -1, "H1"),
]


def work(job):
    i, seed, n = job
    _, h1, runs, skew, false = CASES[i]
    rng, c = random.Random(f"final/{i}/{seed}"), {}

    def add(k, x=1):
        c[k] = c.get(k, 0) + x
    for _ in range(n):
        rows = study(rng, h1, runs, skew)
        res = action.decide(rows)
        for h, r in res.items():
            for k in ("holds", "contradicted"):
                add((h, k), r["outcome"] == k)
        add("any false", any(res[h]["outcome"] == "holds" for h in false.split() if h != "-"))
        for q in res["H1"]["parts"]:
            for m in action.SIZES["log"]:
                add((q["goal"], m, action.size(list(q["v"].values()), "log", m)))
        rev = [x["both"] for x in action.reversals(rows).values()]
        same = sum(x != "no" for x in rev)
        add("shown", rev.count("shown"))
        add("same", same)
        add("consistent", same >= 6)
    return i, c


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
    part = max(n // 8, 1)
    total = [{} for _ in CASES]
    with Pool(int(os.environ.get("JOBS", 8))) as p:
        for i, c in p.imap_unordered(work, [(i, s, part) for i in range(len(CASES)) for s in range(8)]):
            for k, x in c.items():
                total[i][k] = total[i].get(k, 0) + x
    n = part * 8

    def pct(c, k):
        return 100 * c.get(k, 0) / n
    print(f"{n} simulated studies per case; standard error at 5%: {100 * math.sqrt(0.05 * 0.95 / n):.1f} points. In % of studies.")
    print("a false claim: at least one hypothesis that is false in this case was said to hold. con = contradicted")
    print("The last two cases are false only for a wider population of services; see REVIEW.md\n")
    print(f"{'case':<44}{'false':<8}{'a false':>8}{'H1':>7}{'con':>6}{'H2':>7}{'con':>6}   victims: shown / same direction   6 of 8 or more")
    for (name, _, _, _, false), c in zip(CASES, total):
        print(f"{name:<44}{false:<8}" + (f"{pct(c, 'any false'):>8.1f}" if false != "-" else f"{'':>8}")
              + "".join(f"{pct(c, (h, 'holds')):>7.1f}{pct(c, (h, 'contradicted')):>6.1f}" for h in ("H1", "H2"))
              + f"{c['shown'] / n:>13.1f} / {c['same'] / n:.1f}{pct(c, 'consistent'):>28.1f}")
    print("\nSize of the two halves of H1, apart from the test: % of studies that say larger / smaller than the limit (the rest: unclear)")
    print(f"{'case':<44}" + "".join(f"{f'{g} {100 * m:.0f}%':>16}" for g in action.GOALS for m in action.SIZES["log"]))
    for (name, *_), c in list(zip(CASES, total))[:11]:
        print(f"{name:<44}" + "".join(f"{pct(c, (g, m, 'larger')):>9.0f} / {pct(c, (g, m, 'smaller')):<4.0f}" for g in action.GOALS for m in action.SIZES["log"]))


if __name__ == "__main__":
    main()
