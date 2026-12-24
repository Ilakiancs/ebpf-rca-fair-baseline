#!/usr/bin/env python3
"""Does the t-test on eight service values support a claim about their AVERAGE when the services differ? (COMMON-MEAN.md)

  python3 results-aws-action/common_mean.py     (about a minute; no study data, only the pilot's runs)

1  the counterexample, through decide() of analysis/action.py
2  what the t-test does protect against: random search for its worst error
3  is it plausible? effects and noise measured in the pilot
4  established alternatives: errors, then power
5  the test that passes, with more runs per service in the D setting

RULE, WRITTEN BEFORE THE FIRST RUN OF PART 4: a test may carry the claim "on average over these eight services" only if (a) there is a proof that it keeps
its level for normal values with unequal effects AND unequal variances, and (b) it accepts H1 falsely in at most 6% of studies (5% plus simulation error)
in every case of part 4. Power is reported but plays no part in the choice.
"""
import glob
import math
import os
import random
import sys
from functools import lru_cache
from multiprocessing import Pool
from statistics import mean, stdev

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "results-aws-action", "history"))
import action_draft2 as action  # noqa: E402  the analysis as of draft 2, which this file is about

T7, T1 = action.t_crit(0.05, 7), action.t_crit(0.05, 1)
SURE = ([1.5] * 8, [0.05] * 8)  # a half of H1 that always passes, so that all the error is that of the other half
# one block's log ratio, sd. Gate runs: the same for every service. Pilot: per service (currency, recommendation, cart, productcatalog)
GATES = {"p99": [0.168], "mean": [0.105]}


# --- the tests; d[v] = (run 1, run 2), each the mean of its 3 blocks -------------------------------------------------
def t_test(d):
    x = [(a + b) / 2 for a, b in d]
    s = stdev(x)
    return mean(x) > T7 * s / math.sqrt(8)


@lru_cache(None)
def crit(df):
    lo = math.floor(df)
    return action.t_crit(0.05, lo) + (1 / lo - 1 / df) / (1 / lo - 1 / (lo + 1)) * (action.t_crit(0.05, lo + 1) - action.t_crit(0.05, lo))


def satterthwaite(d):
    """Welch-Satterthwaite: the variance of each service from its own two runs, degrees of freedom estimated"""
    u = [(a - b) ** 2 / 4 for a, b in d]
    df = sum(u) ** 2 / sum(x * x for x in u)
    return mean((a + b) / 2 for a, b in d) > crit(round(df, 2)) * math.sqrt(sum(u)) / 8


def separate(d):
    """Banerjee (1960), equation 10: the same variance, but every service's part carries its own t value (1 degree of freedom).
    Proved to keep its level for normal values, whatever the means and variances."""
    return mean((a + b) / 2 for a, b in d) > T1 * math.sqrt(sum((a - b) ** 2 / 4 for a, b in d)) / 8


def separate_n(d):
    """The same for any number of runs per service"""
    n, m = len(d[0]), [sum(x) / len(x) for x in d]
    var = sum((y - a) ** 2 for x, a in zip(d, m) for y in x) / (n * (n - 1))
    return sum(m) > action.t_crit(0.05, n - 1) * math.sqrt(var)


TESTS = {"t-test (registered)": t_test, "Satterthwaite": satterthwaite, "Banerjee": separate}


# --- 1 ---------------------------------------------------------------------------------------------------------------
def rows(rng, theta, sd, h2):
    """Rows as table() makes them. theta, sd: of a service's value in the tested half; the other half is certain. h2: test H2 and let H1 be certain."""
    out = []
    for v in range(8):
        for s in action.SETTINGS if h2 else [action.MAIN]:
            for rep in (1, 2) if s == action.MAIN else (1,):
                r = {"victim": f"v{v}", "setting": s, "repeat": rep, "deployment": rep, "names_slices": "burst", "names_share": "short",
                     "freeze_burst_mean": 0.0, "freeze_short_mean": 0.3 + rng.gauss(0, 0.01), "freeze_short_p99": 0.0}
                if h2:  # the average of 8 settings, one of them with two runs, has sd / sqrt(7.5 / 64)
                    r["freeze_burst_p99"] = rng.gauss(theta[v], sd[v] / math.sqrt(7.5) * 8)
                for g, (t, e) in {"p99": SURE if h2 else (theta, sd), "mean": SURE}.items():
                    r[f"flips_freeze_{g}"] = [rng.gauss(t[v], e[v] * math.sqrt(6)) for _ in range(3)]
                out.append(r)
    return out


def counter(job):
    h2, d, k, seed, n = job
    rng, c = random.Random(f"1/{job}"), 0.05
    theta, sd, h = [c] * 7 + [-7 * c], [d * c] * 7 + [k * c], "H2" if h2 else "H1"
    return job, sum(action.decide(rows(rng, theta, sd, h2))[h]["outcome"] == "holds" for _ in range(n))


# --- 2, 3 ------------------------------------------------------------------------------------------------------------
def rate(job):
    """Error of the t-test on 8 values with these means and sds"""
    theta, sd, n, seed = job
    rng, hits = random.Random(seed), 0
    for _ in range(n):
        x = [rng.gauss(t, s) for t, s in zip(theta, sd)]
        m = sum(x) / 8
        hits += m > 0 and 56 * m * m > T7 * T7 * sum((y - m) ** 2 for y in x)
    return hits / n


def random_case(rng, average_zero):
    k = rng.choice((1, 2, 3, 4))
    big = 10 ** rng.uniform(-1, 1.5)
    sd = [10 ** rng.uniform(-1.5, 0.3) for _ in range(8 - k)] + [big * rng.uniform(0.5, 1.5) for _ in range(k)]
    if not average_zero:
        return [-rng.choice((0, 0, 1)) * 10 ** rng.uniform(-2, 1) for _ in range(8)], sd
    t = [rng.uniform(0, 2) for _ in range(8 - k)] + [-rng.uniform(0, 2) for _ in range(k)]
    return [x - mean(t) for x in t], sd


def pilot():
    """service -> goal -> (effects in the four registered D runs, effects in the seven trial conditions); a run has one reading per action"""
    out = {}
    for kind, pat in enumerate(("2026*_D_*", "trial/*/*")):
        for d in sorted(glob.glob(os.path.join(ROOT, "results-aws-culprit", pat))):
            if kind and ("_D_" not in d or "/two-cpu/" in d):  # like this study: two busy pods and the victim on one CPU
                continue
            r = action.pilot.Run(d)
            p = {x["phase"]: x for x in r.label["phases"]}
            if not {"freeze_culprit", "freeze_innocent"} <= set(p):
                continue
            for g, sign in (("p99", -1), ("mean", 1)):
                e = sign * math.log(p["freeze_culprit"][action.GOALS[g]] / p["freeze_innocent"][action.GOALS[g]])
                out.setdefault(r.label["victim"], {}).setdefault(g, ([], []))[kind].append(e)
    return out


def drawn(rng, data, g, wide, root):
    """Eight services drawn from the pilot's four, each with its own effect and noise, shifted so that the average effect is exactly 0"""
    theta, sd = [], []
    for _ in range(8):
        reg, trial = data[rng.choice(sorted(data))][g]
        theta.append(rng.choice(trial) if wide else mean(reg))
        sd.append(stdev(reg) / math.sqrt(root))
    return [t - mean(theta) for t in theta], sd


# --- 4 ---------------------------------------------------------------------------------------------------------------
NULLS = ["no effect in any service", "seven at +0.05, one at -0.35 and noisy", "same, noise only between runs", "two at -0.3 and noisy", "one service 5 times as noisy",
         "+0.3 in four services, -0.3 in four", "1 reading in 20 is 3 times too slow", "pilot's services, average 0", "pilot's trial conditions, average 0"]
SCALES = {"pilot's effect": 1, "three quarters": 0.75, "half": 0.5, "a quarter": 0.25}
EFFECT, BETWEEN = {"p99": 0.361, "mean": 0.146}, {"p99": 0.186, "mean": 0.087}


def values(rng, theta, block, between=False, slow=False):
    """d[v] = (run 1, run 2). block: sd of one block's log ratio. between: that whole sd is shared by the 3 blocks of a run."""
    def run(t, s):
        if slow:
            f = lambda: rng.gauss(0, s / math.sqrt(2)) + (math.log(3) if rng.random() < 0.05 else 0)
            return t + mean(f() - f() for _ in range(3))
        return rng.gauss(t, s if between else s / math.sqrt(3))
    return [(run(t, s), run(t, s)) for t, s in zip(theta, block)]


def compare(job):
    kind, name, noise, seed, n, data = job
    rng, hits = random.Random(f"4/{kind}/{name}/{noise}/{seed}"), dict.fromkeys(TESTS, 0)
    for _ in range(n):
        if kind == "null":
            theta, sd, kw = [0.0] * 8, [0.168] * 8, {}
            if name.startswith(("seven", "same")):
                theta, sd = [0.05] * 7 + [-0.35], [0.06] * 7 + [1.0]
                kw["between"] = name.startswith("same")
            elif name.startswith("two"):
                theta, sd = [0.1] * 6 + [-0.3] * 2, [0.06] * 6 + [0.8] * 2
            elif name.startswith("one service"):
                sd = [0.168] * 7 + [0.84]
            elif name.startswith("+0.3"):
                theta = [0.3] * 4 + [-0.3] * 4
            elif name.startswith("1 reading"):
                kw["slow"] = True
            elif name.startswith("pilot"):
                theta, sd = drawn(rng, data, "p99", "trial" in name, 1)
            half = [values(rng, theta, sd, **kw)]
        else:
            half = []
            for g in EFFECT:
                pool = GATES[g] if noise == "gates" else [stdev(x[g][0]) for x in data.values()]
                theta = [EFFECT[g] * SCALES[name] + rng.gauss(0, BETWEEN[g]) for _ in range(8)]
                half.append(values(rng, theta, [rng.choice(pool) for _ in range(8)], between=noise == "pilot, between runs"))
        for k, f in TESTS.items():
            hits[k] += all(f(d) for d in half)
    return (kind, name, noise), hits


def more_runs(job):
    """Banerjee's test with n runs per service -> accepted. Null: random sets of effects and variances with average 0, 500 studies each."""
    name, noise, n, seed, count, data = job
    rng, hits = random.Random(f"5/{name}/{noise}/{n}/{seed}"), 0
    if name == "null":
        top = 0
        for _ in range(count):
            theta, sd = random_case(rng, True)
            top = max(top, sum(separate_n([[rng.gauss(t, s) for _ in range(n)] for t, s in zip(theta, sd)]) for _ in range(500)) / 500)
        return job[:3], top
    for _ in range(count):
        ok = True
        for g in EFFECT:
            pool = GATES[g] if noise == "gates" else [stdev(x[g][0]) for x in data.values()]
            div = 1 if noise == "pilot, between runs" else math.sqrt(3)
            d = []
            for _ in range(8):
                t, s = rng.gauss(EFFECT[g] * SCALES[name], BETWEEN[g]), rng.choice(pool) / div
                d.append([rng.gauss(t, s) for _ in range(n)])
            ok = ok and separate_n(d)
        hits += ok
    return job[:3], hits


def main():
    data, seeds = pilot(), range(8)
    with Pool(int(os.environ.get("JOBS", 8))) as pool:
        print("1. COUNTEREXAMPLE THROUGH decide(): seven services at +c, one at -7c, so the average is exactly 0. The other half is certain. % of studies in which the hypothesis HOLDS")
        ks = (1, 2, 3, 4, 6, 8, 12, 20)
        for h2, n in ((False, 750), (True, 250)):
            got = {}
            for (_, d, k, _, _), h in pool.imap_unordered(counter, [(h2, d, k, s, n) for d in (0.2, 1, 2) for k in ks for s in seeds]):
                got[d, k] = got.get((d, k), 0) + h
            print(f"  {'H2' if h2 else 'H1'}, {8 * n} studies per cell; sd of the noisy service's value, in c:" + "".join(f"{k:>7}" for k in ks))
            for d in (0.2, 1, 2):
                print(f"      sd of the other seven {d} c{'':<{35 - len(str(d))}}" + "".join(f"{100 * got[d, k] / (8 * n):>7.1f}" for k in ks))
        two = [pool.apply_async(counter, ((False, 1, k, f"seed {s}", 20000),)) for k in (4, 5, 6) for s in (1, 2)]
        print("      two independent seeds, 20000 studies each, sd 1 c and " + "; ".join(f"{k} c: {a.get()[1] / 200:.2f}, {b.get()[1] / 200:.2f}" for k, a, b in zip((4, 5, 6), two[::2], two[1::2])))

        print("\n2. WHAT THE t-TEST PROTECTS AGAINST: worst error among 4000 random sets of effects and variances (the worst 16 rerun with 100000 draws)")
        for zero, name in ((False, "no service has a positive effect"), (True, "the AVERAGE effect is 0")):
            rng = random.Random(3)
            c = [random_case(rng, zero) for _ in range(4000)]
            q = pool.map(rate, [(*x, 1500, i) for i, x in enumerate(c)], chunksize=20)
            top = sorted(range(4000), key=lambda i: -q[i])[:16]
            print(f"  {name:<36}{100 * max(pool.map(rate, [(*c[i], 100000, f'again {i}') for i in top])):>6.1f}%")

        print("\n3. IS IT PLAUSIBLE? The pilot, one reading per action and run; log ratio, positive as H1 predicts")
        print(f"  {'':<24}{'p99: mean, sd of 4 runs':>26}{'range in 7 trials':>20}{'mean: mean, sd':>18}{'range in 7 trials':>20}")
        for v, x in data.items():
            print(f"  {v:<24}" + "".join(f"{f'{mean(x[g][0]):+.2f}, {stdev(x[g][0]):.3f}':>{w}}{f'{min(x[g][1]):+.2f} to {max(x[g][1]):+.2f}':>20}" for g, w in (("p99", 26), ("mean", 18))))
        print("  Eight services drawn from these four with their own effects and noise, shifted to an average of 0; 1000 such sets each, error of the t-test:")
        for g in action.GOALS:
            for wide in (False, True):
                for root, how in ((6, "noise between blocks"), (2, "noise between runs")):
                    rng = random.Random(f"3/{g}/{wide}/{root}")
                    q = sorted(pool.map(rate, [(*drawn(rng, data, g, wide, root), 4000, i) for i in range(1000)], chunksize=10))
                    print(f"    {g:<5}{'effects of the trial conditions' if wide else 'effects of the registered runs':<33}{how:<22}median {100 * q[500]:>4.1f}%   95th percentile {100 * q[950]:>4.1f}%   worst {100 * q[-1]:>4.1f}%"
                          f"   above 6%: {sum(x > 0.06 for x in q) / 10:>4.1f}% of the sets")

        jobs = [("null", x, "", s, 2500, data) for x in NULLS for s in seeds] + [("power", x, y, s, 1000, data) for x in SCALES for y in ("gates", "pilot", "pilot, between runs") for s in seeds]
        got = {}
        for key, h in pool.imap_unordered(compare, jobs):
            for k, x in h.items():
                got[key, k] = got.get((key, k), 0) + x
        print("\n4. ALTERNATIVES. Average effect exactly 0 in the tested half, the other half certain: % of 20000 studies in which H1 is falsely accepted\n" + f"  {'':<62}" + "".join(f"{k:>21}" for k in TESTS))
        for x in NULLS:
            print(f"  {x:<62}" + "".join(f"{got[('null', x, ''), k] / 200:>21.1f}" for k in TESTS))
        worst = {k: max(got[("null", x, ""), k] / 200 for x in NULLS) for k in TESTS}
        print(f"  {'worst':<62}" + "".join(f"{worst[k]:>21.1f}" for k in TESTS))
        print("  RULE, part (b), at most 6% everywhere: " + ", ".join(f"{k} {'passes' if x <= 6 else 'FAILS'}" for k, x in worst.items()))
        print("  An effect in both halves: % of 8000 studies in which H1 is accepted")
        for y in ("gates", "pilot", "pilot, between runs"):
            for x in SCALES:
                print(f"  {f'{x}, noise as in the {y}':<62}" + "".join(f"{got[('power', x, y), k] / 80:>21.1f}" for k in TESTS))

        print("\n5. BANERJEE'S TEST WITH MORE D RUNS PER SERVICE: % of 2000 studies in which H1 is accepted")
        ns = (2, 3, 4, 6)
        got = {}
        for key, x in pool.imap_unordered(more_runs, [(x, y, n, s, 250, data) for x in SCALES for y in ("gates", "pilot", "pilot, between runs") for n in ns for s in seeds]):
            got[key] = got.get(key, 0) + x
        print(f"  {'runs per service':<62}" + "".join(f"{n:>9}" for n in ns))
        for y in ("gates", "pilot", "pilot, between runs"):
            for x in SCALES:
                print(f"  {f'{x}, noise as in the {y}':<62}" + "".join(f"{got[x, y, n] / 20:>9.1f}" for n in ns))
        print("  highest error among 800 random sets with average effect 0, 500 studies each (chance alone gives up to about 8 at a true 5): "
              + ", ".join(f"{n} runs {100 * max(x for _, x in pool.map(more_runs, [('null', '', n, s, 100, data) for s in seeds])):.1f}" for n in ns))


if __name__ == "__main__":
    main()
