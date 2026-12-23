#!/usr/bin/env python3
"""Final statistical review of the action study (REVIEW.md). Simulations only, no study data.

  python3 results-aws-action/review_tests.py [studies per case]   (default 4000, under a minute)

A  Where the high error rates come from: is the claim false for the eight services studied, or only for a wider population?
B  Rules for H3 compared on NEW cases. The "bad run" rule had been chosen on the cases in validate_amendment.py, none of which is used here.
C  H1: the registered t-test against randomisation of the action order and an interval for fixed services.

RULE FOR H3, WRITTEN BEFORE THE FIRST RUN OF PART B: H3 stays confirmatory only if the bad-run rule falsely accepts it in at most 6% of
studies (5% plus simulation error) in EVERY case of the groups "runs independent" and "state shared by runs". The second group counts because the
pilot's disagreements were clustered: 8 of 13 for the mean in one service, and all 4 for p99 in one condition, in all four services at once.
The group "wider population" does not count, because no claim is made about other services.
"""
import math
import os
import random
import sys
from functools import lru_cache
from multiprocessing import Pool
from statistics import mean, stdev

ALPHA, M = 0.05, 0.05
T7, T8 = 1.894579, 1.859548  # one-sided 5% points
N_RUNS = 72


def t7(x, above=0.0):
    s = stdev(x)
    return mean(x) > above if s < 1e-12 else (mean(x) - above) / (s / math.sqrt(8)) > T7


# --- A ---------------------------------------------------------------------------------------------------------------
def part_a(rng, case):
    """-> (claim made, claim false for these eight, claim false for the population the services were drawn from)"""
    if case.startswith("H1"):
        e = [-(rng.expovariate(1) - 1) for _ in range(8)]  # population mean 0, a few far below
        true = [0.186 * x for x in e]
        seen = [t + rng.gauss(0, 0.119 * math.sqrt(2 / 6)) for t in true]
        return t7(seen), mean(true) <= 0, True
    loss = 0.2 if "20" in case else 0.5
    bad = [rng.random() < M / loss for _ in range(8)]  # population loss exactly 5 points
    x = [-loss * b + rng.gauss(0, 0.03 / 3) * b for b in bad]
    x.sort()
    x[4] -= 0.25 / 8
    return t7(x, -M), loss * sum(bad) / 8 >= M - 1e-9, True


# --- B ---------------------------------------------------------------------------------------------------------------
@lru_cache(None)
def upper(k, n, a):
    """Clopper-Pearson upper bound of a rate"""
    lo, hi = k / n, 1.0
    for _ in range(40):
        p = (lo + hi) / 2
        c = sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))
        lo, hi = (p, hi) if c > a else (lo, p)
    return hi


def stringer(losses, cap):
    """Stringer's bound from auditing, for a mean of losses in 0..cap most of which are 0. Gains count as 0."""
    z = sorted((min(x / cap, 1) for x in losses if x > 0), reverse=True)
    n = len(losses)
    return cap * (upper(0, n, ALPHA) + sum((upper(j, n, ALPHA) - upper(j - 1, n, ALPHA)) * x for j, x in enumerate(z, 1)))


def betting(losses, cap):
    """Test by betting (Waudby-Smith and Ramdas), with a fixed mixture of stakes. Exact for independent losses <= cap whose AVERAGE mean is
    5 points or more, whatever the single means: E prod(1 + s(M - x)) = prod(1 + s(M - mean_i)) <= 1 by the AM-GM inequality."""
    if cap <= M:
        return True
    top = 1 / (cap - M)
    stakes = [top * f for f in (0.1, 0.2, 0.4, 0.6, 0.8, 0.95, 1.0)]
    return mean(math.prod(max(1 + s * (M - min(x, cap)), 0) for x in losses) for s in stakes) >= 1 / ALPHA


def signflip(x, above):
    """Exact test by flipping signs of the 8 service values; valid if they are symmetric around the mean."""
    d = [v - above for v in x]
    obs, sums = sum(d), [0.0]
    for v in d:
        sums = [s + v for s in sums] + [s - v for s in sums]
    return sum(s >= obs - 1e-12 for s in sums) / 256 <= ALPHA


def h3_rules(runs):
    """runs[v] = 9 pairs (loss if the scores disagree else 0, gap between the pods); the first two are the main setting"""
    weight = [0.5, 0.5] + [1.0] * 7
    x = [-sum(w * r[0] for w, r in zip(weight, rs)) / 8 for rs in runs]
    flat = [w * 1.125 * r[0] for rs in runs for w, r in zip(weight, rs)]  # weighted so that the plain mean of the 72 is the estimate
    big = max(abs(r[1]) for rs in runs for r in rs)
    k = sum(r[0] != 0 for rs in runs for r in rs)
    y = sorted(x)
    y[4] -= big / 8
    return {"t-test": t7(x, -M), "bad run": t7(y, -M), "agreement": t7(x, -M) and upper(k, N_RUNS, ALPHA) * big < M,
            "sign flip": signflip(x, -M), "Stringer, seen gap": stringer(flat, 1.125 * big) < M, "Stringer, any loss": stringer(flat, 1.125) < M,
            "betting, seen gap": betting(flat, 1.125 * big), "betting, any loss": betting(flat, 1.125)}


def h3_case(rng, name):
    """9 runs for each of 8 services. Runs 0 and 1 are the main setting on machines 0 and 1; the others alternate."""
    noise = lambda sd=0.03: rng.gauss(0, sd)
    out = [[(0.0, rng.uniform(0.05, 0.30)) for _ in range(9)] for _ in range(8)]
    where = lambda v, i: i if i < 2 else (v + i) % 2

    def lose(v, i, size, sd=0.03):
        g = size + noise(sd)
        out[v][i] = (g, g)
    cells = [(v, i) for v in range(8) for i in range(9)]
    if name == "one service always loses 40":
        for i in range(9):
            lose(0, i, 0.40)
    elif name == "two services lose 40 half the time":
        for v, i in cells:
            if v < 2 and rng.random() < 0.5:
                lose(v, i, 0.40)
    elif name == "one service loses 60, 2 runs in 3":
        for i in range(9):
            if rng.random() < 2 / 3:
                lose(0, i, 0.60)
    elif name == "every service loses 5 in every run":
        for v, i in cells:
            lose(v, i, 0.05, 0.08)
    elif name == "one setting loses 40 for every service":
        for v in range(8):
            lose(v, 5, 0.40)
    elif name == "rare losses, size varies a lot":
        for v, i in cells:
            if rng.random() < 0.20:
                lose(v, i, 0.25 * math.exp(rng.gauss(0, 0.8) - 0.32), 0.01)
    elif name == "rare losses of 45, rate differs by service":
        for v, i in cells:
            if rng.random() < (0.02, 0.02, 0.05, 0.05, 0.10, 0.10, 0.20, 0.349)[v]:
                lose(v, i, 0.45)
    elif name in ("service state per machine, 25", "service state per machine, 45"):
        size = int(name[-2:]) / 100
        bad = {(v, m): rng.random() < M / size for v in range(8) for m in (0, 1)}
        for v, i in cells:
            if bad[v, where(v, i)]:
                lose(v, i, size)
    elif name == "condition flips for all services on a machine, 45":
        bad = {(m, s): rng.random() < M / 0.45 for m in (0, 1) for s in range(8)}
        for v, i in cells:
            if bad[where(v, i), max(i - 1, 0)]:
                lose(v, i, 0.45)
    elif name == "whole machine flips, 20":
        bad = [rng.random() < 0.25 for _ in range(2)]
        for v, i in cells:
            if bad[where(v, i)]:
                lose(v, i, 0.20)
    elif name == "services drawn from a population, 45":
        for v in range(8):
            if rng.random() < M / 0.45:
                for i in range(9):
                    lose(v, i, 0.45)
    elif name == "harmless, as productcatalog in the pilot":
        for i in range(9):
            if rng.random() < 0.73:
                lose(0, i, -0.05)
    elif name == "true loss 1 (one service, 8)":
        for i in range(9):
            lose(0, i, 0.08)
    elif name == "true loss 1 (45 in 1 run of 45)":
        for v, i in cells:
            if rng.random() < 0.01 / 0.45:
                lose(v, i, 0.45)
    elif name == "true loss 2 (20 in 1 run of 10)":
        for v, i in cells:
            if rng.random() < 0.10:
                lose(v, i, 0.20)
    return out


H3 = {"runs independent, true loss exactly 5": ["one service always loses 40", "two services lose 40 half the time", "one service loses 60, 2 runs in 3",
                                                "every service loses 5 in every run", "one setting loses 40 for every service",
                                                "rare losses, size varies a lot", "rare losses of 45, rate differs by service"],
      "state shared by runs, expected loss 5": ["service state per machine, 25", "service state per machine, 45",
                                                "condition flips for all services on a machine, 45", "whole machine flips, 20"],
      "wider population, expected loss 5": ["services drawn from a population, 45"],
      "H3 is true": ["the scores always agree", "harmless, as productcatalog in the pilot", "true loss 1 (one service, 8)",
                     "true loss 1 (45 in 1 run of 45)", "true loss 2 (20 in 1 run of 10)"]}
RULES = ["t-test", "bad run", "agreement", "sign flip", "Stringer, seen gap", "Stringer, any loss", "betting, seen gap", "betting, any loss"]


# --- C ---------------------------------------------------------------------------------------------------------------
H1 = ["no effect in any service", "+0.3 in four services, -0.3 in four", "+0.1 in seven, -0.7 in one", "-0.1 in seven, +0.7 in one",
      "no effect, one service 5 times as noisy", "no effect, 1 reading in 20 is 3 times too slow", "no effect, blocks of a run move together",
      "no effect, steady drift", "machines differ, sd 0.05", "machines differ, sd 0.10",
      "pilot's effect", "half the pilot's effect", "quarter of the pilot's effect"]
FALSE_H1 = 10


def h1_case(rng, name):
    """d[v][run][block]: log ratio of p99, positive as H1 predicts"""
    sd, theta = 0.119, [0.0] * 8
    if name.startswith("+0.3"):
        theta = [0.3] * 4 + [-0.3] * 4
    elif name.startswith("+0.1"):
        theta = [0.1] * 7 + [-0.7]
    elif name.startswith("-0.1"):
        theta = [-0.1] * 7 + [0.7]
    elif name.endswith("pilot's effect"):
        k = {"p": 1, "h": 0.5, "q": 0.25}[name[0]]
        theta = [0.361 * k + rng.gauss(0, 0.186) for _ in range(8)]
    tau = float(name.split()[-1]) if name.startswith("machines") else 0
    machine = [rng.gauss(0, tau) for _ in range(2)]
    first = [rng.randrange(2) for _ in range(8)]
    d = []
    for v in range(8):
        s = sd * (5 if v == 0 and "5 times" in name else 1)
        gaps = [rng.sample(range(5), 2) for _ in range(3)]  # positions of freezing burst and short in run 1; run 2 is its mirror
        rows = []
        for r in range(2):
            u, row = rng.gauss(0, 0.10) if "together" in name else 0, []
            for b in range(3):
                x = [rng.gauss(0, s), rng.gauss(0, s)]
                if "3 times" in name:
                    x = [y + (math.log(3) if rng.random() < 0.05 else 0) for y in x]
                if "drift" in name:
                    p, q = gaps[b] if r == 0 else [4 - g for g in gaps[2 - b]]
                    x = [x[0] - 0.056 * p, x[1] - 0.056 * q]
                row.append(theta[v] + machine[(first[v] + r) % 2] + u + x[1] - x[0])
            rows.append(row)
        d.append(rows)
    return d


def h1_rules(rng, d):
    v = [mean(d[i][0] + d[i][1]) for i in range(8)]

    def t(x):
        return mean(x) / max(stdev(x), 1e-12)
    # Block b of run 1 and its mirror image in run 2 were randomised together, so their signs are flipped together: 24 units.
    unit = [[(d[i][0][b] + d[i][1][2 - b]) / 6 for b in range(3)] for i in range(8)]
    obs, hits = t(v), 1
    for _ in range(199):
        bits = rng.getrandbits(24)
        hits += t([sum(-u if bits >> (3 * i + b) & 1 else u for b, u in enumerate(unit[i])) for i in range(8)]) >= obs - 1e-12
    se = math.sqrt(sum((mean(x[0]) - mean(x[1])) ** 2 / 4 for x in d)) / 8  # between the two runs of a service, 8 degrees of freedom
    return {"t-test (registered)": t7(v), "randomisation": hits / 200 <= ALPHA, "fixed services": mean(v) / se > T8}


H1_RULES = ["t-test (registered)", "randomisation", "fixed services"]
A = ["H1, a few services far below 0", "H3, losses of 20 in few services", "H3, losses of 50 in few services"]


def work(job):
    part, name, seed, n = job
    rng, c = random.Random(f"review/{part}/{name}/{seed}"), {}
    for _ in range(n):
        if part == "A":
            claim, eight, wide = part_a(rng, name)
            r = {"claim": claim, "eight": claim and eight, "eight_false": eight, "wide": claim and wide}
        elif part == "B":
            r = h3_rules(h3_case(rng, name))
        else:
            r = h1_rules(rng, h1_case(rng, name))
        for k, x in r.items():
            c[k] = c.get(k, 0) + x
    return part, name, c


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
    each = max(n // 8, 1)
    names = [("A", x) for x in A] + [("B", x) for xs in H3.values() for x in xs] + [("C", x) for x in H1]
    total = {k: {} for k in names}
    with Pool(int(os.environ.get("JOBS", 8))) as p:
        for part, name, c in p.imap_unordered(work, [(*k, s, each) for k in names for s in range(8)]):
            for k, x in c.items():
                total[part, name][k] = total[part, name].get(k, 0) + x
    n = each * 8
    pct = lambda key, k: 100 * total[key][k] / n
    print(f"{n} simulated studies per case, one-sided 5%, in % of studies; simulation error about {100 * math.sqrt(.05 * .95 / n):.1f} at 5%\n")
    print("A. THE HIGH ERROR RATES\n" + f"{'':<38}{'claim made':>12}{'false for a wider population':>30}{'false for these eight services':>32}")
    for x in A:
        print(f"{x:<38}{pct(('A', x), 'claim'):>12.1f}{pct(('A', x), 'wide'):>30.1f}{pct(('A', x), 'eight'):>32.1f}")
    print("\nB. RULES FOR H3 ON NEW CASES: how often H3 is accepted\n" + f"{'':<52}" + "".join(f"{r.split(',')[0]:>11}" for r in RULES))
    print(f"{'':<52}" + "".join(f"{(r.split(', ') + [''])[1]:>11}" for r in RULES))
    for g, xs in H3.items():
        print(g)
        for x in xs:
            print(f"  {x:<50}" + "".join(f"{pct(('B', x), r):>11.1f}" for r in RULES))
    count = [x for g in list(H3)[:2] for x in H3[g]]
    worst = {r: max(count, key=lambda x: pct(("B", x), r)) for r in RULES}
    print("worst case that counts: " + "; ".join(f"{r} {pct(('B', worst[r]), r):.1f}" for r in RULES))
    print(f"RULE: H3 with the bad-run rule {'stays confirmatory' if pct(('B', worst['bad run']), 'bad run') <= 6 else 'becomes exploratory'} (worst: {worst['bad run']})")
    print("\nC. H1, one half (p99), the other half certain: how often it is accepted\n" + f"{'':<52}" + "".join(f"{r:>22}" for r in H1_RULES))
    for i, x in enumerate(H1):
        if i in (0, FALSE_H1):
            print("no effect on average in these eight services" if i == 0 else "an effect")
        print(f"  {x:<50}" + "".join(f"{pct(('C', x), r):>22.1f}" for r in H1_RULES))


if __name__ == "__main__":
    main()
