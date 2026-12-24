#!/usr/bin/env python3
"""Error rates and power of H1 as amended (AMENDMENT-1.md), by running decide() of analysis/action.py on simulated studies.

  python3 results-aws-action/validate_amendment.py [studies per case]     (default 8000, about 2 minutes; no study data)

1  why two tests: the independent review's four-machine simulation, 500000 studies per case
2  Banerjee's method: random sets of effects and variances
3  false statements: "holds" and "contradicted"
4  what if runs are not independent: a state of the machine that lasts, drift within a run, carry-over between actions
5  the chance to confirm H1 if machines differ, and single services

H1 is confirmed only if Banerjee's test and the t-test on the machine averages both confirm both halves. Section 4 uses the real order of
actions and runs, made by scripts/run_action.py from the registered seed. Draft 3's simulations, with Banerjee's test alone, are in history/.
"""
import math
import os
import random
import sys
from multiprocessing import Pool
from statistics import mean, stdev

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, d) for d in ("analysis", "scripts")]
import action  # noqa: E402
import common_mean  # noqa: E402
import run_action as ra  # noqa: E402

SEED = action.PROTOCOL["seed"]
WHERE = ra.assign(SEED)
VICTIMS = list(ra.VICTIMS)


class Plan:
    """Position of every main run in the session of its machine"""
    command, seed, victims, settings = "run", SEED, ",".join(ra.VICTIMS), ",".join(ra.SETTINGS)


POSITION = {}
for Plan.deployment in range(1, ra.DEPLOYMENTS + 1):
    POSITION.update({(c[1], c[2]): i for i, c in enumerate(ra.matrix(Plan)) if c[0] == ra.MAIN})
ORDER = {(v, r): ra.order(SEED, ra.MAIN, v, r) for v in VICTIMS for r in range(1, 5)}
SURE = 1.5  # a half of H1 that always passes, so that all the error is that of the other half
READING = {"p99": 0.119, "mean": 0.074}  # sd of one reading, log, gate runs
PILOT = common_mean.pilot()  # service -> goal -> (its four D runs, ...), computed from results-aws-culprit/
EFFECT = {g: mean(mean(x[g][0]) for x in PILOT.values()) for g in READING}
BETWEEN = {g: stdev(mean(x[g][0]) for x in PILOT.values()) for g in READING}  # spread between victims
SPREAD = {g: [stdev(x[g][0]) for x in PILOT.values()] for g in READING}  # sd of a service's four values, one reading per action each
# sd of one run's log ratio (3 blocks): gate runs, the same for every victim; pilot, per victim; pilot, if all of it is between runs
NOISE = {"gates": {g: [s * math.sqrt(2 / 3)] for g, s in READING.items()},
         "pilot": {g: [x / math.sqrt(3) for x in s] for g, s in SPREAD.items()},
         "pilot, between runs": SPREAD}


def rows(half, other=None, blocks=False):
    """As table() makes them, main setting only. half: goal -> victim -> values of the runs (or lists of 3 blocks); machines as planned."""
    out = []
    for i, v in enumerate(VICTIMS):
        for r in range(1, 5):
            row = {"victim": v, "setting": action.MAIN, "repeat": r, "deployment": WHERE[ra.MAIN, v, r], "node": WHERE[ra.MAIN, v, r], "t": 0}
            for g in action.GOALS:
                x = half[g][i][r - 1] if g in half else SURE + 0.01 * ((3 * i + 2 * r * r) % 7)
                row[f"flips_freeze_{g}"] = x if isinstance(x, list) else [x] * 3
            if None not in row["flips_freeze_p99"] + row["flips_freeze_mean"]:
                out.append(row)
    return out


def tally(c, data, want=()):
    """Counts what the study would say, and what each of the two tests would say on its own"""
    rs = rows(data)
    d = action.decide(rs)["H1"]
    c["n"] = c.get("n", 0) + 1
    c[d["outcome"]] = c.get(d["outcome"], 0) + 1
    for t in action.TESTS:
        c[t] = c.get(t, 0) + all(q["tests"][t] == "as predicted" for q in d["parts"])
    if "single" in want:
        both = [x["both"] for x in action.reversals(rs).values()]
        same = sum(x != "no" for x in both)
        for k, x in (("shown", both.count("shown")), ("same", same), ("75%", same >= 6)):
            c[k] = c.get(k, 0) + x
    if "size" in want:
        for g in action.GOALS:
            k = action.size(list(action.main_runs(rs, f"flips_freeze_{g}").values()), 0.10)
            c[g, k] = c.get((g, k), 0) + 1


# --- 1 ---------------------------------------------------------------------------------------------------------------
T3 = action.t_crit(0.05, 3)


def one_half(gauss, theta, sd, rho):
    """Both tests on 8 services x 4 machines, written without decide(). rho: share of the variance that a machine gives to all its runs"""
    a, b, m = sd * math.sqrt(rho), sd * math.sqrt(1 - rho), [gauss(0, 1) for _ in range(4)]
    x = [[t + a * y + b * gauss(0, 1) for y in m] for t in theta]
    avg = [sum(r) / 4 for r in x]
    top = sum(avg) / 8
    within = sum(sum((y - c) ** 2 for y in r) / 12 for r, c in zip(x, avg))
    between = sum((sum(r[j] for r in x) / 8 - top) ** 2 for j in range(4)) / 12
    return top > T3 * math.sqrt(within) / 8, top > T3 * math.sqrt(between)


def four_machines(job):
    rho, seed, n = job
    gauss, hits = random.Random(f"20261224/{job}").gauss, {"n": n}
    for _ in range(n):
        p = one_half(gauss, [0.01] * 7 + [-0.07], 0.02, rho)
        if any(p):
            q = one_half(gauss, [0.02] * 8, 0.01, rho)
            for k, x in (("Banerjee", p[0] and q[0]), ("machine averages", p[1] and q[1]), ("both", all(p + q))):
                hits[k] = hits.get(k, 0) + x
    return rho, hits


# --- 2 ---------------------------------------------------------------------------------------------------------------
def random_sets(job):
    """Highest error over random sets of effects with average 0 and any variances. lost: services with only 3 runs"""
    lost, seed, sets, n = job
    rng, top = random.Random(f"2/{job}"), []
    for i in range(sets):
        k, big = rng.choice((1, 2, 3, 4)), 10 ** rng.uniform(-1, 1.5)
        sd = [10 ** rng.uniform(-1.5, 0.3) for _ in range(8 - k)] + [big * rng.uniform(0.5, 1.5) for _ in range(k)]
        t = [rng.uniform(0, 2) for _ in range(8 - k)] + [-rng.uniform(0, 2) for _ in range(k)]
        t = [x - mean(t) for x in t]
        few = set(rng.sample(range(8), lost))

        def error(m):
            return sum(action.interval([[rng.gauss(a, s) for _ in range(3 if v in few else 4)] for v, (a, s) in enumerate(zip(t, sd))], 0.05)[0] > 0 for _ in range(m)) / m
        top.append((error(n), i, error))
    top.sort(key=lambda x: -x[0])
    return lost, top[0][2](20000)  # the worst again with fresh draws, or chance alone would look like error


# --- 3, 5 ------------------------------------------------------------------------------------------------------------
ZERO, ODD = ([0.0] * 8, [0.1] * 8), ([0.05] * 7 + [-0.35], [0.05] * 7 + [0.25])
STATEMENTS = [("both halves exactly 0", ZERO, ZERO), ("p99 half exactly 0, mean half real", ZERO, None), ("one odd noisy service in the p99 half, average 0", ODD, None),
              ("the same with the odd service above the others", ([-x for x in ODD[0]], ODD[1]), None),
              ("both halves at +0.02 (H1 true, tiny)", ([0.02] * 8, ZERO[1]), ([0.02] * 8, ZERO[1])), ("p99 half reversed at -0.02", ([-0.02] * 8, ZERO[1]), None)]


def statements(job):
    i, rho, seed, n = job
    rng, c = random.Random(f"3/{job}"), {}
    _, p99, avg = STATEMENTS[i]
    for _ in range(n):
        tally(c, {"p99": machines(rng, *p99, rho), **({"mean": machines(rng, *avg, rho)} if avg else {})})
    return (i, rho), c


def machines(rng, theta, sd, rho):
    """Runs of 8 services on 4 machines. A machine moves all its runs alike; rho is that part's share of the average variance of a run"""
    m, a = [rng.gauss(0, math.sqrt(rho * mean(s * s for s in sd))) for _ in range(5)], math.sqrt(1 - rho)
    return [[t + m[WHERE[ra.MAIN, v, r]] + a * rng.gauss(0, s) for r in range(1, 5)] for v, t, s in zip(VICTIMS, theta, sd)]


def power(job):
    scale, noise, rho, seed, n = job
    rng, c = random.Random(f"5/{job}"), {}
    for _ in range(n):
        d = {g: machines(rng, [EFFECT[g] * scale + rng.gauss(0, BETWEEN[g]) for _ in range(8)], [rng.choice(NOISE[noise][g]) for _ in range(8)], rho) for g in EFFECT}
        tally(c, d, () if rho else ("single", "size"))
    return job[:3], c


# --- 4 ---------------------------------------------------------------------------------------------------------------
def lasting(job):
    """A state of the machine that moves the p99 half of all services at once and fades over `memory` runs; share of the variance of a run"""
    share, memory, seed, n = job
    rng, c = random.Random(f"4a/{job}"), {}
    sd = 0.1
    keep = math.exp(-1 / memory) if memory else 0.0
    for _ in range(n):
        state = {}
        for m in range(1, 5):
            x = rng.gauss(0, 1)
            for i in range(22):
                state[m, i] = x
                x = keep * x + math.sqrt(1 - keep * keep) * rng.gauss(0, 1)
        tally(c, {"p99": [[sd * (math.sqrt(share) * state[WHERE[ra.MAIN, v, r], POSITION[v, r]] + math.sqrt(1 - share) * rng.gauss(0, 1)) for r in range(1, 5)] for v in VICTIMS]})
    return job[:2], c


LEVEL = {"none": 0.0, "freeze_burst": -0.9, "freeze_short": -0.9, "halve_burst": -0.4, "halve_short": -0.4}  # log latency; the two pods are equal


def in_order(carry, shape, size):
    """victim -> 4 runs -> what the real order of actions alone does to the p99 half when freezing either pod is equally good"""
    drift = {"steady": lambda x: -size * x, "early": lambda x: size * math.exp(-5 * x)}[shape]
    out = []
    for v in VICTIMS:
        out.append([])
        for r in range(1, 5):
            before, x, k = 0.0, [], 0
            for block in ORDER[v, r]:
                y = {}
                for a in block:
                    y[a] = LEVEL[a] + carry * before + drift(k / 14)
                    before, k = LEVEL[a], k + 1
                x.append(y["freeze_short"] - y["freeze_burst"])
            out[-1].append(mean(x))
    return out


def ordered(job):
    carry, shape, size, sign, seed, n = job
    rng, c = random.Random(f"4b/{job}"), {}
    fixed, sd = in_order(carry, shape, size), READING["p99"] * math.sqrt(2 / 3)
    for _ in range(n):
        tally(c, {"p99": [[sign * x + rng.gauss(0, sd) for x in f] for f in fixed]})
    return job[:4], c


def pilot_residuals():
    """The only data on time: 16 D runs of the culprit pilot, on one machine over 4 hours, less each victim's average"""
    import glob
    out = {}
    runs = [action.pilot.Run(d) for d in sorted(glob.glob(os.path.join(ROOT, "results-aws-culprit", "2026*_D_*")))]
    for g, k in action.GOALS.items():
        e = []
        for r in runs:
            p = {x["phase"]: x for x in r.label["phases"]}
            e.append((r.label["t_baseline"], r.label["victim"], (1 if g == "p99" else -1) * math.log(p["freeze_innocent"][k] / p["freeze_culprit"][k])))
        by = {v: [x for _, w, x in e if w == v] for _, v, _ in e}
        z = [(x - mean(by[v])) / stdev(by[v]) for _, v, x in e]
        shuffled, rng = [], random.Random(1)
        for _ in range(4000):
            new = {v: rng.sample(range(4), 4) for v in by}
            seen, w = dict.fromkeys(by, 0), []
            for _, v, _ in e:
                w.append((by[v][new[v][seen[v]]] - mean(by[v])) / stdev(by[v]))
                seen[v] += 1
            shuffled.append(action.pilot.corr(w[:-1], w[1:]))
        out[g] = action.pilot.corr([t for t, _, _ in e], z), action.pilot.corr(z[:-1], z[1:]), sorted(shuffled)[200], sorted(shuffled)[3800]
    return out


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    part, seeds = max(n // 8, 1), range(8)
    n = part * 8
    pct = lambda c, k: 100 * c.get(k, 0) / c["n"]
    with Pool(int(os.environ.get("JOBS", 8))) as pool:
        def collect(f, jobs):
            got = {}
            for key, c in pool.imap_unordered(f, jobs):
                t = got.setdefault(key, {})
                for k, x in c.items():
                    t[k] = t.get(k, 0) + x
            return got
        print(f"% of simulated studies, at least {n} per figure; standard error at 5%: {100 * math.sqrt(0.0475 / n):.2f} points\n")
        got = collect(four_machines, [(rho, k, 20000) for rho in (0, 0.1, 0.25, 0.5) for k in range(25)])
        print("1. WHY TWO TESTS. The independent review's simulation, rebuilt: p99 effects seven times +0.01 and once -0.07 (average 0), noise 0.02; mean effect")
        print("   0.02, noise 0.01; a machine moves all its runs alike. H1 falsely confirmed, % of 500000 studies; in brackets the review's figures")
        print(f"   {'correlation between runs of a machine':<40}{'Banerjee alone':>20}{'machine averages':>20}{'both required':>20}")
        theirs = {0: (1.36, 4.99, 0.99), 0.25: (8.69, 4.99, 3.81), 0.5: (14.68, 4.95, 4.66)}
        for rho, c in sorted(got.items()):
            print(f"   {rho:<40}" + "".join(f"{f'{pct(c, k):.2f}' + (f' ({theirs[rho][i]:.2f})' if rho in theirs else ' ' * 7):>20}" for i, k in enumerate(("Banerjee", "machine averages", "both"))))

        print("\n2. BANERJEE'S METHOD: highest error over random sets of effects (average 0) and variances; the worst of each 60 sets is run again with 20000 fresh draws")
        worst = {}
        for lost, e in pool.imap_unordered(random_sets, [(k, s, 60, 250) for k in (0,) for s in seeds]):
            worst[lost] = max(worst.get(lost, 0), e)
        print(f"   {100 * worst[0]:.1f}")

        got = collect(statements, [(i, rho, s, part) for i in range(len(STATEMENTS)) for rho in (0, 0.25, 0.5) for s in seeds])
        print("\n3. WHAT THE STUDY WOULD SAY, by the correlation a machine gives to all its runs: % holds / % contradicted")
        print(f"   {'':<56}" + "".join(f"{f'correlation {x}':>20}" for x in (0, 0.25, 0.5)))
        for i, (name, *_) in enumerate(STATEMENTS):
            print(f"   {name:<56}" + "".join(f"{pct(got[i, x], 'holds'):>13.1f} / {pct(got[i, x], 'contradicted'):<4.1f}" for x in (0, 0.25, 0.5)))

        print("\n4. IF RUNS ARE NOT INDEPENDENT. The p99 half is exactly 0 and the mean half certain, so every \"holds\" is false")
        print("   a) a state of the machine that moves all services at once and fades over some runs (8 min each). Real plan. In brackets: Banerjee alone")
        got = collect(lasting, [(share, m, s, part) for share in (0.0, 0.1, 0.25, 0.5) for m in (1, 3, 10, 1000) for s in seeds])
        print(f"   {'share of the variance of a run':<36}" + "".join(f"{x:>18}" for x in ("fades in 1 run", "3 runs", "10 runs", "never")))
        for share in (0.0, 0.1, 0.25, 0.5):
            print(f"   {share:<36.0%}" + "".join(f"{pct(got[share, m], 'holds'):>11.1f} ({pct(got[share, m], 'Banerjee'):.1f})" for m in (1, 3, 10, 1000)))
        print("   b) drift within every run, and carry-over of an action into the next reading. Both pods equally good; real order of actions; noise as in the gates")
        cases = [(0.0, "steady", 0.0), (0.0, "steady", 0.2), (0.0, "steady", 0.57), (0.0, "early", 0.57), (0.05, "steady", 0.0), (0.1, "steady", 0.0), (0.2, "steady", 0.0), (0.1, "early", 0.57)]
        got = collect(ordered, [(*x, sign, s, part) for x in cases for sign in (1, -1) for s in seeds])
        print(f"   {'':<70}{'shift of the average':>21}{'holds':>8}{'if the shift pointed the other way':>36}")
        for c in cases:
            carry, shape, size = c
            name = ", ".join(x for x in ((f"latency falls {1 - math.exp(-size):.0%} " + ("steadily" if shape == "steady" else "early on") if size else ""),
                                         (f"{carry:.0%} of an action left in the next reading" if carry else "")) if x) or "neither"
            print(f"   {name:<70}{mean(map(mean, in_order(*c))):>+21.4f}{pct(got[(*c, 1)], 'holds'):>8.1f}{pct(got[(*c, -1)], 'holds'):>36.1f}")
        print("   c) the pilot's 16 D runs, one machine, 4 h, less each victim's average (90% range if time does not matter, by shuffling):")
        for g, (trend, lag, lo, hi) in pilot_residuals().items():
            print(f"      {g:<5} correlation with time {trend:+.2f}; of a run with the one before {lag:+.2f} ({lo:+.2f} to {hi:+.2f})")

        scales = {"pilot's effect": 1, "three quarters": 0.75, "half": 0.5, "a quarter": 0.25}
        rhos = (0, 0.1, 0.25, 0.5)
        got = collect(power, [(x, y, rho, s, part // 2) for x in scales.values() for y in NOISE for rho in rhos for s in seeds])
        print(f"\n5. THE CHANCE TO CONFIRM H1 with both tests, by the correlation a machine gives to all its runs ({part // 2 * 8} studies per figure)")
        print(f"   {'':<56}" + "".join(f"{x:>8}" for x in rhos) + f"{'Banerjee alone, 0':>20}{'most often contradicted':>26}")
        for y in NOISE:
            for name, x in scales.items():
                print(f"   {name + ', noise as in the ' + y:<56}" + "".join(f"{pct(got[x, y, rho], 'holds'):>8.0f}" for rho in rhos)
                      + f"{pct(got[x, y, 0], 'Banerjee'):>20.0f}{max(pct(got[x, y, rho], 'contradicted') for rho in rhos):>26.1f}")
        print("\n   Single services and size, machines all alike")
        print(f"   {'':<56}{'shown in':>10}{'same direction':>16}{'75% met':>9}{'p99 > 10%':>11}{'mean > 10%':>12}")
        for y in NOISE:
            for name, x in scales.items():
                c = got[x, y, 0]
                print(f"   {name + ', noise as in the ' + y:<56}{c['shown'] / c['n']:>10.1f}{c['same'] / c['n']:>16.1f}{pct(c, '75%'):>9.0f}{pct(c, ('p99', 'larger')):>11.0f}{pct(c, ('mean', 'larger')):>12.0f}")


if __name__ == "__main__":
    main()
