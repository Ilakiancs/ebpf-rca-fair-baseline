#!/usr/bin/env python3
"""Analyses Block Q (active-only socket polling against eBPF on delay bursts) as pre-registered in
results-aws-active/PREREG.md.

Runs are windowed and scored as in analysis/aws.py and fastpoll.py (windows aligned to the injection,
scorer v3, max over a source's metrics, reciprocal rank of the victim per run). The sock_diag poller ran
every 100 ms with per-namespace TCP hash tables. Its all-sockets arms sd<k> are as in Block P; its
active-only arms sda<k> keep only sockets that received a segment in the last k ms, and are 0 when a pod
had sockets but none active (collector2.py).

Primary tests, 1 s windows (one-sided Wilcoxon signed-rank on per-run reciprocal ranks, zsplit,
Holm-corrected over A1-A3; mixed model with a random intercept per victim and leave-one-victim-out as
robustness):
  A1 noninf  sda100_rtt_max_ms not worse than ebpf_srtt_max_us by more than 0.1
  A2 sup     sda100_rtt_max_ms better than sd100_rtt_max_ms
  A3 noninf  sda1000_rtt_max_ms not worse than ebpf_srtt_max_us by more than 0.1
Secondary tests, reported uncorrected with the same robustness checks:
  A1-A3 again in 5 s windows
  B1 sup     ebpf_srtt_max_us better than sd100_rtt_max_ms, 1 s windows (Block P's exploratory result)
  B2 sup     ebpf_srtt_max_us better than sd1000_rtt_max_ms, 1 s windows (Block P's secondary P1)
  B3 noninf  A0+K+S+SDA100 not worse than the eBPF arm E by more than 0.1, 1 s windows
Descriptive:
  D1  AC@1 and MRR of every source's max RTT and of the two-metric arms, per burst level, per victim
      group (Block P's four victims, the four new ones) and pooled, in both window sizes
  D2  the poller's CPU time per node
  D3  the post-hoc approximation of Block P (a 1 s value equal to the previous one set to 0: sdr<k>,
      ssr1) against the real active-only arm: MRR, and the share of runs with the same rank
  D4  MRR per victim of eBPF, sd100 and sda100, both window sizes
  D5  RCAEval's rankers on the arms E, SD100 and SDA100 (baselines.py --aws, see PREREG.md)

Needs numpy, pandas, scipy and statsmodels.
Usage: python3 activepoll.py [pilot dir] [--block results-aws-active] [--tex <table path>]
"""
import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze as an  # noqa: E402
import aws  # noqa: E402
import fastpoll as fp  # noqa: E402

BLOCK = "results-aws-active"
INTERVALS = fp.INTERVALS
SDA = {k: [f"sda{k}_rtt_mean_ms", f"sda{k}_rtt_max_ms"] for k in INTERVALS}
NOEBPF_A100 = "A0+K+S+SDA100 (no eBPF, active 100 ms polling)"
ACTIVE_ARMS = {**{f"SDA{k} active sock_diag {k} ms": SDA[k] for k in INTERVALS},
               NOEBPF_A100: an.APP + an.KERNEL + an.SS_POLL + SDA[100]}
OLD_VICTIMS = {"currencyservice", "productcatalogservice", "cartservice", "recommendationservice"}
# D3: Block P's post-hoc stand-in for an active-only poller, computed from the all-sockets series.
REPEAT_ZERO = {"sd100_rtt_max_ms": "sdr100_rtt_max_ms", "sd1000_rtt_max_ms": "sdr1000_rtt_max_ms",
               "ss1_rtt_max_ms": "ssr1_rtt_max_ms"}

PRIMARY = [("A1", "sda100_rtt_max_ms", "ebpf_srtt_max_us", "noninf"),
           ("A2", "sda100_rtt_max_ms", "sd100_rtt_max_ms", "sup"),
           ("A3", "sda1000_rtt_max_ms", "ebpf_srtt_max_us", "noninf")]
SECONDARY_W1 = [("B1", "ebpf_srtt_max_us", "sd100_rtt_max_ms", "sup"),
                ("B2", "ebpf_srtt_max_us", "sd1000_rtt_max_ms", "sup"),
                ("B3", NOEBPF_A100, "E eBPF", "noninf")]


def windowed(run_dir, window):
    """aws.windowed, plus the repeat-zero series of D3, derived before windowing."""
    with open(os.path.join(run_dir, "label.json")) as f:
        label = json.load(f)
    df = pd.read_csv(aws.metrics_path(run_dir))
    df = df[~df["service"].isin(aws.EXCLUDE)]
    extra = []
    for src, dst in REPEAT_ZERO.items():
        s = df[df["metric"] == src].sort_values("time")
        rep = s.groupby(["service", "pod"])["value"].diff() == 0
        extra.append(s.assign(metric=dst, value=s["value"].where(~rep, 0.0)))
    df = pd.concat([df] + extra, ignore_index=True)
    inject = label["inject_time"]
    df["time"] = inject + np.floor((df["time"] - inject) / window) * window
    is_max = df["metric"].str.contains("_max_")
    a = df[is_max].groupby(["time", "service", "metric"])["value"].max()
    b = df[~is_max].groupby(["time", "service", "metric"])["value"].mean()
    wide = pd.concat([a, b]).unstack(["service", "metric"]).sort_index()
    return label, wide, {}


def analyse(root, window):
    aws.ARMS = {**aws.ARMS, **fp.FAST_ARMS, **ACTIVE_ARMS}
    aws.windowed = windowed
    df, _ = aws.per_run(root, window)
    df = df[df["fault"] == "bdelay"].copy()
    df["group"] = np.where(df["victim"].isin(OLD_VICTIMS), "Block P victims", "new victims")
    prim = pd.DataFrame([fp.test(df, *t) for t in PRIMARY])
    prim["p_holm"] = aws.holm(prim["p"])
    prim["holds"] = prim["p_holm"] < 0.05
    sec = pd.DataFrame([fp.test(df, *t) for t in SECONDARY_W1]) if window == 1.0 else pd.DataFrame()
    metrics = (["ebpf_srtt_max_us", "ss1_rtt_max_ms", "ssr1_rtt_max_ms"]
               + [f"sd{k}_rtt_max_ms" for k in INTERVALS] + [f"sda{k}_rtt_max_ms" for k in INTERVALS]
               + list(REPEAT_ZERO.values())[:2])
    arm_names = (["E eBPF", "S1 socket polling 1s", fp.NOEBPF_100, NOEBPF_A100]
                 + [f"SD{k} sock_diag {k} ms" for k in INTERVALS] + list(ACTIVE_ARMS)[:len(INTERVALS)])
    rows = []
    groups = ([(("level", l), g) for l, g in df.groupby("level")]
              + [(("group", l), g) for l, g in df.groupby("group")] + [(("pooled", "pooled"), df)])
    for (kind, level), g in groups:
        for m in dict.fromkeys(metrics + arm_names):
            rr = g[m].dropna()
            rows.append({"by": kind, "level": level, "source": m, "n": len(rr), "ac1": (rr == 1).mean(),
                         "mrr": rr.mean()})
    d1 = pd.DataFrame(rows)
    d3 = []
    for approx, real in (("sdr100_rtt_max_ms", "sda100_rtt_max_ms"), ("sdr1000_rtt_max_ms", "sda1000_rtt_max_ms")):
        both = df[[approx, real]].dropna()
        d3.append({"approx": approx, "real": real, "n": len(both), "mrr_approx": both[approx].mean(),
                   "mrr_real": both[real].mean(), "same_rank": (both[approx] == both[real]).mean()})
    d4 = df.groupby("victim")[["ebpf_srtt_max_us", "sd100_rtt_max_ms", "sda100_rtt_max_ms"]].mean()
    return df, prim, sec, d1, pd.DataFrame(d3), d4


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pilot", nargs="?", default=os.path.join(os.path.dirname(__file__), ".."))
    ap.add_argument("--block", default=BLOCK)
    ap.add_argument("--tex")
    args = ap.parse_args()
    root = os.path.join(args.pilot, args.block)
    out = {}
    fmt = lambda v: f"{v:.3g}"  # noqa: E731
    for window in (1.0, 5.0):
        df, prim, sec, d1, d3, d4 = analyse(root, window)
        out[window] = d1
        sfx = "" if window == 1 else "_w5"
        kind = "primary (Holm over A1-A3)" if window == 1 else "secondary (uncorrected; p_holm for reference)"
        print(f"\n=== {window:g} s windows: {len(df)} valid burst runs, {df['victim'].nunique()} victims ===")
        print(f"A1-A3, {kind}:\n" + prim.to_string(index=False, float_format=fmt))
        if len(sec):
            print("\nB1-B3, secondary (uncorrected):\n" + sec.to_string(index=False, float_format=fmt))
            sec.to_csv(os.path.join(root, "tests_secondary.csv"), index=False)
        pooled = d1[d1["by"] == "pooled"].set_index("source")[["ac1", "mrr"]]
        print("\nD1 pooled\n" + pooled.to_string(float_format=lambda v: f"{v:.2f}"))
        print("\nD1 MRR by level and victim group\n"
              + d1[d1["by"] != "pooled"].pivot(index="source", columns="level", values="mrr")
              .to_string(float_format=lambda v: f"{v:.2f}"))
        print("\nD3 repeat-zero approximation against the active-only arm\n" + d3.to_string(index=False, float_format=fmt))
        print("\nD4 MRR per victim\n" + d4.to_string(float_format=lambda v: f"{v:.2f}"))
        prim.to_csv(os.path.join(root, f"tests{sfx}.csv"), index=False)
        d1.to_csv(os.path.join(root, f"accuracy{sfx}.csv"), index=False)
        d3.to_csv(os.path.join(root, f"approx{sfx}.csv"), index=False)
        d4.to_csv(os.path.join(root, f"per_victim{sfx}.csv"))
    cost = fp.poller_cost(root)
    if len(cost):
        summ = cost.groupby("node")[["pods", "pct_core", "ms_per_pod_poll"]].agg(["mean", "std"])
        print("\nD2 100 ms poller cost per node:\n" + summ.to_string(float_format=lambda v: f"{v:.4g}"))
        cost.to_csv(os.path.join(root, "poller_cost.csv"), index=False)
    if args.tex:
        p1, p5 = (out[w][out[w]["by"] == "pooled"].set_index("source") for w in (1.0, 5.0))
        lab = {"ebpf_srtt_max_us": "eBPF", "ss1_rtt_max_ms": "\\texttt{ss}, 1\\,s",
               "sd100_rtt_max_ms": "sock\\_diag, all sockets, 100\\,ms",
               "sd1000_rtt_max_ms": "sock\\_diag, all sockets, 1\\,s",
               "sda100_rtt_max_ms": "sock\\_diag, active only, 100\\,ms",
               "sda1000_rtt_max_ms": "sock\\_diag, active only, 1\\,s"}
        arms = {"E eBPF": "E (eBPF arm)", fp.NOEBPF_100: "A0+K+S+SD100 (no eBPF)",
                NOEBPF_A100: "A0+K+S+SDA100 (no eBPF)"}
        lines = ["% Generated by analysis/activepoll.py; do not edit by hand.",
                 "\\begin{tabular}{@{}lcccc@{}}", "\\toprule",
                 " & \\multicolumn{2}{c}{1\\,s windows} & \\multicolumn{2}{c}{5\\,s windows} \\\\",
                 "\\cmidrule(lr){2-3}\\cmidrule(l){4-5}",
                 "Max RTT from & \\ACone & MRR & \\ACone & MRR \\\\", "\\midrule"]
        row = lambda m, name: (f"{name} & {p1.loc[m, 'ac1']:.2f} & {p1.loc[m, 'mrr']:.2f} & "  # noqa: E731
                               f"{p5.loc[m, 'ac1']:.2f} & {p5.loc[m, 'mrr']:.2f} \\\\")
        lines += [row(m, n) for m, n in lab.items()]
        lines += ["\\midrule", "Arm & & & & \\\\"] + [row(m, n) for m, n in arms.items()]
        lines += ["\\bottomrule", "\\end{tabular}"]
        open(args.tex, "w").write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
