#!/usr/bin/env python3
"""Exploratory follow-up to Block P (not pre-registered; written after analysis/fastpoll.py had run).

Two results of results-aws-fast/RESULTS.md were left unexplained:
  1. sock_diag and ss, both reading tcpi_rtt once per second, ranked the victim differently.
  2. In 1 s windows, eBPF beat sock_diag polling at every interval, 100 ms included.

This script looks at the victim's and the other services' maximum RTT second by second:
  A  bursts caught: share of bursts in which a source's value in the seconds around the burst
     (-0.5 to +2.5 s from its nominal start) exceeded the 95th percentile of its baseline, and how often
     two sources disagree on a burst
  B  the victim's mean robust z (scorer v3 terms) by second within the 7 s burst cycle, and the same
     for the other services
  C  what scorer v3 ranks on in 1 s windows: per run, the victim's median z over the fault window and
     the highest median z among the other services, and which service that is
  D  service-seconds in which eBPF saw no segment (its RTT is 0) while the poller reported an RTT, and
     seconds whose value repeats the previous second's exactly (a stale RTT of an idle connection)
  E  post-hoc check of D: reciprocal rank with the four low-traffic services (LOW) removed from the
     candidates. No victim is one of them, so this can only raise MRR; it shows how much of the gap they cause.
  F  exploratory tests behind "every interval": in 5 s windows, sock_diag at each interval not worse than
     eBPF by more than the margin; in 1 s windows, eBPF better than sock_diag at each interval. Uncorrected,
     same test as fastpoll.py (one-sided Wilcoxon, zsplit).

Usage: python3 fastpoll_explore.py [pilot dir]
"""
import glob
import os
import sys

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aws  # noqa: E402
import fastpoll as fp  # noqa: E402

SRC = {"ebpf": "ebpf_srtt_max_us", "sd100": "sd100_rtt_max_ms", "sd1000": "sd1000_rtt_max_ms",
       "ss1": "ss1_rtt_max_ms"}
PERIOD, BURSTS = 7, 13
LOW = {"paymentservice", "checkoutservice", "emailservice", "shippingservice"}


def zscores(wide, inject, end):
    """Robust z of every column in the fault window, exactly as analyze.robust_scores (v3) builds it."""
    t = wide.index.to_numpy(float)
    normal, fault = wide[t < inject], wide[(t >= inject) & (t <= end)]
    med = normal.median()
    iqr = normal.quantile(0.75) - normal.quantile(0.25)
    level = normal.abs().quantile(0.95).groupby(level="metric").transform("median")
    iqr = np.maximum(iqr, np.maximum(0.05 * med.abs(), 0.01 * level))
    iqr = iqr.where(iqr > 0, 1.0)
    return ((fault - med) / iqr).abs()


def main():
    root = os.path.join(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), ".."),
                        fp.BLOCK)
    caught, phase, ranks, idle, stale, excl = [], [], [], [], [], []
    for d in sorted(glob.glob(os.path.join(root, "2026*"))):
        label, wide, _ = aws.windowed(d, 1.0)
        if not label.get("valid", True):
            continue
        run, victim, inj = os.path.basename(d), label["service"], label["inject_time"]
        # A: bursts caught by the victim's value
        v = wide.xs(victim, level="service", axis=1)
        t = v.index.to_numpy(float) - inj
        base = v[t < 0]
        for k in range(BURSTS):
            sel = (t >= PERIOD * k - 0.5) & (t < PERIOD * k + 2.5)
            if sel.any():
                caught.append({"run": run, "k": k, **{s: bool(v[c][sel].max() > base[c].quantile(0.95))
                                                      for s, c in SRC.items()}})
        # B and C: z by second in the cycle, and the median z that v3 ranks on
        z = zscores(wide, inj, label["end_time"])
        rel = np.round(z.index.to_numpy(float) - inj).astype(int) % PERIOD
        for s, c in SRC.items():
            zz = z.xs(c, level="metric", axis=1)
            for svc in zz.columns:
                phase.append(pd.DataFrame({"src": s, "victim": svc == victim, "phase": rel, "z": zz[svc].values}))
            mz = zz.median().sort_values(ascending=False)
            others = mz.drop(victim)
            ranks.append({"run": run, "src": s, "rank": list(mz.index).index(victim) + 1, "victim_mz": mz[victim],
                          "top_other": others.index[0], "top_other_mz": others.iloc[0]})
        # E: ranks without the low-traffic services, at both resolutions
        for w in (1.0, 5.0):
            _, wd, _ = aws.windowed(d, w) if w != 1.0 else (label, wide, None)
            zw = zscores(wd, inj, label["end_time"])
            for s, c in SRC.items():
                mz = zw.xs(c, level="metric", axis=1).median()
                for drop in (False, True):
                    m = (mz.drop([x for x in LOW if x in mz.index]) if drop else mz).sort_values(ascending=False)
                    excl.append({"window": w, "src": s, "without_low": drop,
                                 "rr": 1 / (list(m.index).index(victim) + 1)})
        # D: seconds with no eBPF segment but a polled RTT
        e = wide.xs("ebpf_srtt_max_us", level="metric", axis=1)
        p = wide.xs("sd100_rtt_max_ms", level="metric", axis=1)
        for svc in e.columns:
            if svc in p.columns:
                idle.append(pd.DataFrame({"service": svc, "idle": (e[svc] == 0) & p[svc].notna()}))
        for s in ("ebpf", "sd100"):
            x = wide.xs(SRC[s], level="metric", axis=1)
            for svc in x.columns:
                stale.append({"src": s, "low": svc in LOW, "stale": (x[svc].diff() == 0).mean()})

    b = pd.DataFrame(caught)
    print(f"A. bursts caught ({len(b)} bursts, 32 runs):")
    print("   " + "  ".join(f"{s} {b[s].mean():.2f}" for s in SRC))
    print(f"   sd1000 and ss1 disagree on {(b.sd1000 ^ b.ss1).mean():.2f} of bursts "
          f"({(b.sd1000 ^ b.ss1).sum()}); eBPF and sd100 on {(b.ebpf ^ b.sd100).mean():.2f}")
    per = b.groupby("run")[list(SRC)].mean()
    aws.ARMS = {**aws.ARMS, **fp.FAST_ARMS}
    df5, _ = aws.per_run(root, 5.0)
    df5 = df5.set_index("run")
    rho = spearmanr(per.sd1000 - per.ss1, df5.loc[per.index, "sd1000_rtt_max_ms"] - df5.loc[per.index, "ss1_rtt_max_ms"])
    print(f"   per run, bursts caught (sd1000 - ss1) against reciprocal rank (sd1000 - ss1), 5 s windows: "
          f"Spearman {rho.statistic:.2f}, p = {rho.pvalue:.3f}")

    ph = pd.concat(phase)
    print("\nB. mean z by second within the 7 s cycle (1 s windows), victim:")
    print(ph[ph.victim].groupby(["src", "phase"]).z.mean().unstack().round(1).to_string())
    print("   other services:")
    print(ph[~ph.victim].groupby(["src", "phase"]).z.mean().unstack().round(2).to_string())

    r = pd.DataFrame(ranks)
    print("\nC. what v3 ranks on in 1 s windows (median over runs):")
    print(r.groupby("src")[["victim_mz", "top_other_mz"]].median().round(2).to_string())
    print("   service with the highest median z other than the victim (runs):")
    for s in ("ebpf", "sd100"):
        print(f"   {s}: " + ", ".join(f"{k} {n}" for k, n in r[r.src == s].top_other.value_counts().items()))

    i = pd.concat(idle)
    i = i[i.service != "loadgenerator"]
    print(f"\nD. service-seconds with no eBPF segment but a polled RTT: {i.idle.mean():.2f}")
    print("   " + ", ".join(f"{k} {v:.2f}" for k, v in i.groupby("service").idle.mean().sort_values(ascending=False).items() if v > 0))
    st = pd.DataFrame(stale).groupby(["src", "low"]).stale.mean()
    print(f"   seconds repeating the previous value: sd100 {st['sd100', True]:.2f} on {sorted(LOW)}, "
          f"{st['sd100', False]:.2f} elsewhere; eBPF {st['ebpf', True]:.2f} and {st['ebpf', False]:.2f} (its repeats are mostly 0)")

    print("\nF. exploratory tests per interval (uncorrected one-sided p; LOVO = largest p leaving one victim out):")
    for w, kind in ((5.0, "noninf"), (1.0, "sup")):
        df = fp.analyse(root, w)[0]
        for k in fp.INTERVALS:
            a, b = (f"sd{k}_rtt_max_ms", "ebpf_srtt_max_us") if kind == "noninf" else ("ebpf_srtt_max_us", f"sd{k}_rtt_max_ms")
            t = fp.test(df, f"{int(w)}s", a, b, kind)
            print(f"   {int(w)} s windows, {'sd%d not worse than eBPF' % k if kind == 'noninf' else 'eBPF better than sd%d' % k}: "
                  f"MRR {t['rr_a']:.3f} vs {t['rr_b']:.3f}, p = {t['p']:.2g}, LOVO max p = {t['lovo_max_p']:.2g}")

    x = pd.DataFrame(excl).groupby(["window", "without_low", "src"]).rr.mean().unstack()
    print("\nE. MRR with and without the low-traffic services as candidates (post hoc):")
    print(x[list(SRC)].round(3).to_string())


if __name__ == "__main__":
    main()
