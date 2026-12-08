#!/usr/bin/env python3
"""Analyses Block P (sub-second socket polling against eBPF on delay bursts) as pre-registered in
results-aws-fast/PREREG.md.

Runs are windowed and scored exactly as in analysis/aws.py (5 s windows aligned to the injection,
scorer v3, max over a source's metrics). The sock_diag poller ran every 100 ms with per-namespace TCP
hash tables; the 200 ms, 500 ms and 1 s arms are every 2nd, 5th and 10th of its polls.

Registered tests (bursts of both levels pooled, one-sided Wilcoxon signed-rank on per-run reciprocal
ranks with zsplit, Holm-corrected over P1-P3; mixed model with a random intercept per victim and
leave-one-victim-out as robustness, as in aws.py):
  P1 sup     ebpf_srtt_max_us better than sd1000_rtt_max_ms (R5 with sock_diag at 1 s)
  P2 noninf  sd100_rtt_max_ms not worse than ebpf_srtt_max_us by more than 0.1
  P3 noninf  the best telemetry without eBPF with 100 ms polling (A0+K+S+SD100) not worse than
             the eBPF arm E by more than 0.1
Reported without a directional hypothesis:
  Q1  AC@1 and MRR of every polling interval (max metric and two-metric arm), eBPF and ss at 1 s, per
      burst level and pooled
  Q2  the 100 ms poller's CPU time per node (% of one core) and per pod per poll (ms)
  Q3  sd1000 against ss1 (both 1 s): mean paired difference in reciprocal rank of the max metric
  and every result again with 1 s windows (secondary).

Needs numpy, pandas, scipy and statsmodels.
Usage: python3 fastpoll.py [pilot dir] [--tex <table path>]
"""
import argparse
import glob
import json
import os
import sys

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze as an  # noqa: E402
import aws  # noqa: E402
import victims as vi  # noqa: E402

BLOCK = "results-aws-fast"
INTERVALS = [100, 200, 500, 1000]  # ms
SD = {k: [f"sd{k}_rtt_mean_ms", f"sd{k}_rtt_max_ms"] for k in INTERVALS}
NOEBPF_100 = "A0+K+S+SD100 (no eBPF, 100 ms polling)"
FAST_ARMS = {**{f"SD{k} sock_diag {k} ms": SD[k] for k in INTERVALS},
             NOEBPF_100: an.APP + an.KERNEL + an.SS_POLL + SD[100]}
TESTS = [("P1", "ebpf_srtt_max_us", "sd1000_rtt_max_ms", "sup"),
         ("P2", "sd100_rtt_max_ms", "ebpf_srtt_max_us", "noninf"),
         ("P3", NOEBPF_100, "E eBPF", "noninf")]
MARGIN = aws.MARGIN


def test(df, tid, a, b, kind):
    d = (df[a] - df[b]).dropna()
    g = df.loc[d.index].assign(d=d)
    shift = MARGIN if kind == "noninf" else 0.0
    x = g["d"] + shift
    p = wilcoxon(x, zero_method="zsplit", alternative="greater").pvalue if (x != 0).any() else np.nan
    est, lo, hi, _ = vi.mixed(g)
    lovo = [wilcoxon(g[g["victim"] != v]["d"] + shift, zero_method="zsplit", alternative="greater").pvalue
            for v in g["victim"].unique()]
    return {"test": tid, "a": a, "b": b, "kind": kind, "n": len(g), "victims": g["victim"].nunique(),
            "rr_a": g[a].mean(), "rr_b": g[b].mean(), "diff": g["d"].mean(), "p": p,
            "mixed": est, "mixed_lo": lo, "mixed_hi": hi, "lovo_max_p": max(lovo) if lovo else np.nan}


def analyse(root, window):
    aws.ARMS = {**aws.ARMS, **FAST_ARMS}
    df, arms = aws.per_run(root, window)
    df = df[df["fault"] == "bdelay"]
    res = pd.DataFrame([test(df, *t) for t in TESTS])
    res["p_holm"] = aws.holm(res["p"])
    res["holds"] = res["p_holm"] < 0.05
    metrics = ["ebpf_srtt_max_us", "ss1_rtt_max_ms"] + [f"sd{k}_rtt_max_ms" for k in INTERVALS]
    arm_names = ["E eBPF", "S1 socket polling 1s"] + [f"SD{k} sock_diag {k} ms" for k in INTERVALS] + [NOEBPF_100]
    rows = []
    for level, g in list(df.groupby("level")) + [("pooled", df)]:
        for m in metrics + arm_names:
            rr = g[m].dropna()
            rows.append({"level": level, "source": m, "n": len(rr), "ac1": (rr == 1).mean(), "mrr": rr.mean()})
    q1 = pd.DataFrame(rows)
    d = (df["sd1000_rtt_max_ms"] - df["ss1_rtt_max_ms"]).dropna()
    q3 = {"n": len(d), "mean_diff": d.mean(), "same_rank": (d == 0).mean()}
    return df, res, q1, q3


def poller_cost(root):
    rows = []
    for path in glob.glob(os.path.join(root, "*", "poller_*.json")):
        try:
            c = json.load(open(path))
        except (OSError, ValueError):
            continue
        if not c.get("polls") or c.get("user_s") is None:
            continue
        secs = c["polls"] * c["interval_s"]
        cpu = c["user_s"] + c["sys_s"]
        rows.append({"run": os.path.basename(os.path.dirname(path)), "node": os.path.basename(path)[7:-5],
                     "pods": c["pods"], "polls": c["polls"], "pct_core": 100 * cpu / secs,
                     "ms_per_pod_poll": 1000 * cpu / c["polls"] / c["pods"]})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pilot", nargs="?", default=os.path.join(os.path.dirname(__file__), ".."))
    ap.add_argument("--tex")
    args = ap.parse_args()
    root = os.path.join(args.pilot, BLOCK)
    out = {}
    for window in (5.0, 1.0):
        df, res, q1, q3 = analyse(root, window)
        out[window] = (res, q1)
        sfx = "" if window == 5 else "_w1"
        print(f"\n=== {window:g} s windows: {len(df)} valid burst runs, {df['victim'].nunique()} victims ===")
        print(res.to_string(index=False, float_format=lambda v: f"{v:.3g}"))
        print("\nQ1\n" + q1.pivot(index="source", columns="level", values="mrr").to_string(float_format=lambda v: f"{v:.2f}"))
        print(q1.pivot(index="source", columns="level", values="ac1").to_string(float_format=lambda v: f"{v:.2f}"))
        print(f"\nQ3 sd1000 - ss1 (reciprocal rank, max metric): {q3}")
        res.to_csv(os.path.join(root, f"tests{sfx}.csv"), index=False)
        q1.to_csv(os.path.join(root, f"accuracy{sfx}.csv"), index=False)
        pd.DataFrame([q3]).to_csv(os.path.join(root, f"sd_vs_ss{sfx}.csv"), index=False)
    cost = poller_cost(root)
    if len(cost):
        summ = cost.groupby("node")[["pods", "pct_core", "ms_per_pod_poll"]].agg(["mean", "std"])
        print("\nQ2 100 ms poller cost per node:\n" + summ.to_string(float_format=lambda v: f"{v:.4g}"))
        cost.to_csv(os.path.join(root, "poller_cost.csv"), index=False)
    if args.tex:
        p5, p1 = (out[w][1][out[w][1]["level"] == "pooled"].set_index("source") for w in (5.0, 1.0))
        lab = {"ebpf_srtt_max_us": "eBPF", "ss1_rtt_max_ms": "\\texttt{ss}, 1\\,s",
               **{f"sd{k}_rtt_max_ms": f"sock\\_diag, {k}\\,ms" for k in INTERVALS}}
        arms = {"E eBPF": "E (eBPF arm)", NOEBPF_100: "A0+K+S+SD100 (no eBPF)"}
        lines = ["% Generated by analysis/fastpoll.py; do not edit by hand.",
                 "\\begin{tabular}{@{}lcccc@{}}", "\\toprule",
                 " & \\multicolumn{2}{c}{5\\,s windows} & \\multicolumn{2}{c}{1\\,s windows} \\\\",
                 "\\cmidrule(lr){2-3}\\cmidrule(l){4-5}",
                 "Max RTT from & \\ACone & MRR & \\ACone & MRR \\\\", "\\midrule"]
        row = lambda m, name: (f"{name} & {p5.loc[m, 'ac1']:.2f} & {p5.loc[m, 'mrr']:.2f} & "
                               f"{p1.loc[m, 'ac1']:.2f} & {p1.loc[m, 'mrr']:.2f} \\\\")
        lines += [row(m, n) for m, n in lab.items()]
        lines += ["\\midrule", "Arm & & & & \\\\"] + [row(m, n) for m, n in arms.items()]
        lines += ["\\bottomrule", "\\end{tabular}"]
        open(args.tex, "w").write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
