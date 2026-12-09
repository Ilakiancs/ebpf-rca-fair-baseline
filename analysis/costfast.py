#!/usr/bin/env python3
"""Analyses Block S as pre-registered in results-aws-costfast/PREREG.md.

Cost of each mode (% of one core: user + system CPU of the collector and its parser, plus BPF program
run time) in every cell of idle pods x extra HTTP load.
  S1  at 200 idle pods and no extra load, the CO-RE collector (1 s ticks) costs less than the sock_diag
      poller at 100 ms: one-sided Welch t-test on the run costs
  S2  the same at 200 idle pods and 32,000 requests per second
  S3  at 0 idle pods and 32,000 requests per second, the 100 ms poller costs less than the CO-RE collector
S1-S3 are Holm-corrected, alpha = 0.05.
  D1  mean and SD of every mode's cost per cell
  D2  ratio of the 100 ms poller's cost to the CO-RE collector's per cell (geometric means), 95% CI from
      a Welch interval on the log costs
  D3  crossover: per load level, OLS cost ~ total pods for each of the two modes; the pod count at which
      the lines meet, with a bootstrap 95% interval (runs resampled within mode and cell, 5,000 times);
      undefined if they do not meet at a positive pod count
  D4  the pollers' CPU time per pod per poll (ms) per cell; the 100 ms poller's measured cost at 200 idle
      pods against the paper's linear extrapolation (0.063 ms per pod per poll, 212 pods: 13.4%)
  D5  the CO-RE collector's BPF events per second and run time per event per load level
  D6  established TCP sockets in the pod namespaces and node CPU use per cell

Needs numpy, pandas, scipy and statsmodels.
Usage: python3 costfast.py <results-aws-costfast dir> [--tex <table path>]
"""
import argparse
import glob
import json
import os

import numpy as np
import pandas as pd
from scipy import stats

B = 5000
EBPF, FAST, SLOW = "ebpf_core1", "sockdiag01", "sockdiag1"
INTERVAL = {FAST: 0.1, SLOW: 1.0}
TESTS = [("S1", 200, 0, EBPF, FAST), ("S2", 200, 32000, EBPF, FAST), ("S3", 0, 32000, FAST, EBPF)]
PAPER_MS, PAPER_PODS = 0.063, 212


def load(root):
    rows = []
    for f in sorted(glob.glob(os.path.join(root, "runs", "*", "run.json"))):
        r = json.load(open(f))
        c = r["cost"]
        w = c["window_s"]
        src = 100 * (c["user_s"] + c["sys_s"]) / w
        bpf = 100 * c.get("bpf_run_ns", 0) / 1e9 / w
        row = {k: r[k] for k in ("mode", "repeat", "idle", "qps", "pods", "child_ehash", "pod_sockets",
                                 "node_busy_frac", "ctxt_per_s")}
        row.update(cpu_pct=src + bpf, bpf_pct=bpf,
                   kev_s=c.get("bpf_run_cnt", 0) / w / 1e3 if r["mode"] == EBPF else np.nan,
                   ns_per_event=c["bpf_run_ns"] / c["bpf_run_cnt"] if c.get("bpf_run_cnt") else np.nan)
        if r["mode"] in INTERVAL and c.get("polls") and c.get("pods"):
            row["ms_per_pod_poll"] = 1e3 * (c["user_s"] + c["sys_s"]) / c["polls"] / c["pods"]
        rows.append(row)
    return pd.DataFrame(rows)


def holm(ps):
    order = np.argsort(ps)
    out, run = np.empty(len(ps)), 0.0
    for k, i in enumerate(order):
        run = max(run, min(1.0, (len(ps) - k) * ps[i]))
        out[i] = run
    return out


def cell(d, mode, idle, qps):
    return d[(d["mode"] == mode) & (d["idle"] == idle) & (d["qps"] == qps)]["cpu_pct"].to_numpy()


def ratio_ci(a, b):
    """Geometric-mean ratio a/b with a Welch 95% interval on the log costs."""
    la, lb = np.log(a), np.log(b)
    diff = la.mean() - lb.mean()
    va, vb = la.var(ddof=1) / len(la), lb.var(ddof=1) / len(lb)
    se = np.sqrt(va + vb)
    dof = (va + vb) ** 2 / (va ** 2 / (len(la) - 1) + vb ** 2 / (len(lb) - 1)) if se > 0 else np.inf
    q = stats.t.ppf(0.975, dof) if np.isfinite(dof) else 1.96
    return np.exp(diff), np.exp(diff - q * se), np.exp(diff + q * se)


def crossover(d, qps, rng=None):
    pts = {}
    for m in (EBPF, FAST):
        x = d[(d["mode"] == m) & (d["qps"] == qps)]
        if rng is not None:
            x = x.groupby("idle", group_keys=False).apply(lambda g: g.sample(len(g), replace=True, random_state=rng))
        pts[m] = np.polyfit(x["pods"], x["cpu_pct"], 1)
    (b1, a1), (b2, a2) = pts[FAST], pts[EBPF]
    if b1 == b2:
        return np.nan
    p = (a2 - a1) / (b1 - b2)
    return p if p > 0 else np.nan


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--tex")
    args = ap.parse_args()
    d = load(args.root)
    print(f"{len(d)} runs; child_ehash values: {sorted(d['child_ehash'].unique())}")

    rows = []
    for tid, idle, qps, a, b in TESTS:
        x, y = cell(d, a, idle, qps), cell(d, b, idle, qps)
        t = stats.ttest_ind(x, y, equal_var=False, alternative="less")
        rows.append({"test": tid, "idle": idle, "qps": qps, "a": a, "b": b, "n_a": len(x), "n_b": len(y),
                     "mean_a": x.mean(), "mean_b": y.mean(), "t": t.statistic, "p": t.pvalue})
    tests = pd.DataFrame(rows)
    tests["p_holm"] = holm(tests["p"].to_numpy())
    tests["holds"] = tests["p_holm"] < 0.05
    tests.to_csv(os.path.join(args.root, "tests.csv"), index=False)
    print("\nS1-S3 (one-sided Welch, Holm):")
    print(tests.round(4).to_string(index=False))

    g = d.groupby(["idle", "qps", "mode"])
    d1 = g["cpu_pct"].agg(["mean", "std", "size"]).unstack("mode")
    d1.to_csv(os.path.join(args.root, "cost_by_cell.csv"))
    print("\nD1 cost (% of one core):")
    print(d1.round(3).to_string())

    rr = []
    for (idle, qps), _ in d.groupby(["idle", "qps"]):
        r, lo, hi = ratio_ci(cell(d, FAST, idle, qps), cell(d, EBPF, idle, qps))
        rr.append({"idle": idle, "qps": qps, "ratio_fast_ebpf": r, "lo": lo, "hi": hi})
    d2 = pd.DataFrame(rr)
    d2.to_csv(os.path.join(args.root, "ratio.csv"), index=False)
    print("\nD2 100 ms poller / CO-RE collector (geometric means, 95% CI):")
    print(d2.round(3).to_string(index=False))

    rng = np.random.default_rng(20261209)
    cx = []
    for qps in sorted(d["qps"].unique()):
        est = crossover(d, qps)
        boots = np.array([crossover(d, qps, rng) for _ in range(B)])
        ok = boots[np.isfinite(boots)]
        cx.append({"qps": qps, "crossover_pods": est,
                   "lo": np.percentile(ok, 2.5) if len(ok) else np.nan,
                   "hi": np.percentile(ok, 97.5) if len(ok) else np.nan, "defined_share": len(ok) / B})
    d3 = pd.DataFrame(cx)
    d3.to_csv(os.path.join(args.root, "crossover.csv"), index=False)
    print("\nD3 pod count at which the 100 ms poller costs as much as the CO-RE collector:")
    print(d3.round(1).to_string(index=False))

    d4 = d[d["mode"].isin(INTERVAL)].groupby(["mode", "idle", "qps"])["ms_per_pod_poll"].mean().unstack("qps")
    d4.to_csv(os.path.join(args.root, "ms_per_pod_poll.csv"))
    print("\nD4 poller CPU per pod per poll (ms):")
    print(d4.round(4).to_string())
    meas = cell(d, FAST, 200, 0)
    pods200 = d[(d["idle"] == 200)]["pods"].mean()
    extrap = PAPER_MS * PAPER_PODS * 10 / 1000 * 100  # ms per poll x pods x 10 polls/s -> % of a core
    print(f"   100 ms poller at 200 idle pods ({pods200:.0f} pods), no extra load: {meas.mean():.2f}% "
          f"(paper's extrapolation to {PAPER_PODS} pods: {extrap:.1f}%)")

    e = d[d["mode"] == EBPF].groupby("qps")[["kev_s", "ns_per_event", "bpf_pct"]].agg(["mean", "std"])
    e.to_csv(os.path.join(args.root, "ebpf_events.csv"))
    print("\nD5 CO-RE collector events and run time:")
    print(e.round(2).to_string())

    d6 = d.groupby(["idle", "qps"])[["pods", "pod_sockets", "node_busy_frac", "ctxt_per_s"]].mean()
    d6.to_csv(os.path.join(args.root, "cells.csv"))
    print("\nD6 cells:")
    print(d6.round(2).to_string())

    if args.tex:
        m = d.groupby(["idle", "qps", "mode"])["cpu_pct"].mean().unstack("mode")
        pods = d.groupby(["idle"])["pods"].median()
        lines = ["% Generated by analysis/costfast.py; do not edit by hand.",
                 "\\begin{tabular}{@{}rrrrrr@{}}", "\\toprule",
                 "Pods & Requests/s & eBPF, 1\\,s & sock\\_diag, 1\\,s & sock\\_diag, 100\\,ms & 100\\,ms / eBPF \\\\",
                 "\\midrule"]
        for (idle, qps), r in m.iterrows():
            q = d2[(d2["idle"] == idle) & (d2["qps"] == qps)].iloc[0]
            lines.append(f"{pods[idle]:.0f} & {qps:,} & {r[EBPF]:.2f} & {r[SLOW]:.2f} & {r[FAST]:.2f} & "
                         f"{q['ratio_fast_ebpf']:.2f} \\\\".replace(",", "{,}"))
        lines += ["\\bottomrule", "\\end{tabular}"]
        with open(args.tex, "w") as fh:
            fh.write("\n".join(lines) + "\n")
        print(f"\nwrote {args.tex}")


if __name__ == "__main__":
    main()
