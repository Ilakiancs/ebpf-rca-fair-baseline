#!/usr/bin/env python3
"""Analysis of the multi-node AWS experiments, as fixed in results-aws/PREREG.md.

Each node's collector writes 1 s rows with its own timestamps. Rows are binned into windows aligned
to the injection time (5 s by default, as in the paper's collector; --window 1 for the raw rows):
  *_max_* metrics take the window maximum, every other metric the window mean (ss_rtt_*, the 5 s
  polling arm, has one sample per 5 s window). Scorer v3 then ranks services exactly as analyze.py.

Reports:
  - the primary family R1-R5 on Block R (Holm-corrected), the same contrasts on Block N (N1-N5),
    F1-F3 on Block F and X1-X5 on Block X (Sock Shop), each with a mixed model (1 | victim) and leave-one-victim-out robustness;
  - AC@1 / AC@3 / MRR per fault and arm (aws_arms.csv);
  - for culprit runs, whether the culprit pod's CPU use shows in its own A0 metrics.

Needs numpy, pandas, scipy and statsmodels.
Usage: python3 aws.py [pilot dir] [--window 5]   (writes aws_tests.csv and aws_arms.csv there)
"""
import argparse
import json
import os
import sys
import warnings

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze as an  # noqa: E402
import victims as vi  # noqa: E402

warnings.filterwarnings("ignore")

K_EXT = an.KERNEL + ["psi_mem_full", "psi_io_full", "mem_high_per_s", "mem_max_per_s"]
E_EXT = an.EBPF + ["offcpu_blocked_per_s", "offcpu_blocked_max_us", "reclaim_per_s"]
ARMS = {**an.ARMS, "K+ kernel counters (ext.)": K_EXT, "E+ eBPF (ext.)": E_EXT}
EXCLUDE = an.EXCLUDE_SERVICES | {"noisy"}  # the culprit pod has no baseline (PREREG, Analysis)
MARGIN = 0.1
NOEBPF_FAST = "A0+K+S+S1 (no eBPF, fast polling)"
# (id, block folder, fault prefix, a, b, kind); kind: "noninf" (a not worse than b) or "sup" (a > b)
CORE = [
    ("1", "neighbor", "K kernel counters", "E eBPF", "noninf"),
    ("2", "loss", "K kernel counters", "E eBPF", "noninf"),
    ("3", "delay", "S socket polling", "E eBPF", "noninf"),
    ("4", "bdelay", "E eBPF", NOEBPF_FAST, "sup"),
    ("5", "bdelay", "ebpf_srtt_max_us", "ss1_rtt_max_ms", "sup"),
]
TESTS = ([("R" + i, "results-aws", f, a, b, k) for i, f, a, b, k in CORE]
         + [("N" + i, "results-aws-ns", f, a, b, k) for i, f, a, b, k in CORE]
         + [("F1", "results-aws-new", "mem", "K+ kernel counters (ext.)", "E+ eBPF (ext.)", "noninf"),
            ("F2", "results-aws-new", "io", "K+ kernel counters (ext.)", "E+ eBPF (ext.)", "noninf"),
            ("F3", "results-aws-new", "culprit", "K kernel counters", "E eBPF", "noninf")]
         + [("X" + i, "results-aws-x", f, a, b, k) for i, f, a, b, k in CORE])


def metrics_path(run_dir):
    """metrics.csv, or metrics.csv.gz as stored in the repository."""
    p = os.path.join(run_dir, "metrics.csv")
    return p if os.path.exists(p) else p + ".gz"


def windowed(run_dir, window):
    with open(os.path.join(run_dir, "label.json")) as f:
        label = json.load(f)
    df = pd.read_csv(metrics_path(run_dir))
    extra = {}
    if label["fault"] == "culprit":  # descriptive: is the culprit's CPU use visible?
        c = df[(df["service"] == "noisy") & (df["metric"] == "cpu_usage")]
        inside = c[(c["time"] >= label["inject_time"]) & (c["time"] <= label["end_time"])]["value"]
        extra["culprit_cpu"] = inside.mean() if len(inside) else np.nan
    df = df[~df["service"].isin(EXCLUDE)]
    inject = label["inject_time"]
    df["time"] = inject + np.floor((df["time"] - inject) / window) * window
    is_max = df["metric"].str.contains("_max_")
    a = df[is_max].groupby(["time", "service", "metric"])["value"].max()
    b = df[~is_max].groupby(["time", "service", "metric"])["value"].mean()
    wide = pd.concat([a, b]).unstack(["service", "metric"]).sort_index()
    return label, wide, extra


def per_run(root, window):
    rows, arm_rows = [], []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if not os.path.exists(os.path.join(d, "label.json")) or not os.path.exists(metrics_path(d)):
            continue
        label, wide, extra = windowed(d, window)
        if not label.get("valid", True):
            print(f"skip {name}: {label.get('invalid_reason')}")
            continue
        s = an.robust_scores(wide, label["inject_time"], label["end_time"], "v3")
        if s is None:
            print(f"skip {name}: not enough samples")
            continue
        truth = label["service"]
        row = {"run": name, "fault": label["fault"], "level": str(label["level"]), "victim": truth,
               "node": label.get("node"), **extra}
        for arm, metrics in ARMS.items():
            r = an.rank_of(s, metrics, truth)
            row[arm] = 1 / r if r else np.nan
            if r:
                arm_rows.append({"block": os.path.basename(root), "fault": label["fault"],
                                 "level": str(label["level"]), "arm": arm, "rank": r})
        for m in s.index.get_level_values("metric").unique():
            per = s.xs(m, level="metric").sort_values(ascending=False)
            row[m] = 1 / (list(per.index).index(truth) + 1) if truth in per.index else np.nan
        rows.append(row)
    return pd.DataFrame(rows), pd.DataFrame(arm_rows)


def holm(ps):
    ps = np.asarray(ps, dtype=float)
    order = np.argsort(ps)
    adj = np.empty_like(ps)
    running = 0.0
    for i, j in enumerate(order):
        running = max(running, (len(ps) - i) * ps[j])
        adj[j] = min(1.0, running)
    return adj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pilot", nargs="?", default=os.path.join(os.path.dirname(__file__), ".."))
    ap.add_argument("--window", type=float, default=5.0)
    args = ap.parse_args()
    cache, arms_all, out = {}, [], []
    for tid, block, fault, a, b, kind in TESTS:
        root = os.path.join(args.pilot, block)
        if not os.path.isdir(root):
            continue
        if block not in cache:
            cache[block], arms = per_run(root, args.window)
            arms_all.append(arms)
        df = cache[block]
        if df.empty or a not in df or b not in df:
            continue
        df = df[df["fault"] == fault].copy()
        df["d"] = df[a] - df[b]
        df = df.dropna(subset=["d"])
        if df.empty:
            continue
        shift = MARGIN if kind == "noninf" else 0.0
        x = df["d"] + shift
        p = wilcoxon(x, zero_method="zsplit", alternative="greater").pvalue if (x != 0).any() else np.nan
        est, lo, hi, _ = vi.mixed(df)
        lovo = [wilcoxon(df[df["victim"] != v]["d"] + shift, zero_method="zsplit",
                         alternative="greater").pvalue for v in df["victim"].unique()]
        out.append({"test": tid, "block": block, "fault": fault, "a": a, "b": b, "kind": kind, "n": len(df),
                    "victims": df["victim"].nunique(), "rr_a": df[a].mean(), "rr_b": df[b].mean(),
                    "diff": df["d"].mean(), "p": p, "mixed": est, "mixed_lo": lo, "mixed_hi": hi,
                    "lovo_max_p": max(lovo) if lovo else np.nan})
    res = pd.DataFrame(out)
    if res.empty:
        print("no runs found")
        return
    res["p_holm"] = np.nan
    prim = res["test"].str.startswith("R")
    if prim.any():
        res.loc[prim, "p_holm"] = holm(res.loc[prim, "p"])
    suffix = "" if args.window == 5 else f"_w{args.window:g}"
    res.to_csv(os.path.join(args.pilot, f"aws_tests{suffix}.csv"), index=False)
    arms = pd.concat(arms_all)
    tab = arms.assign(ac1=arms["rank"] <= 1, ac3=arms["rank"] <= 3, rr=1 / arms["rank"]) \
        .groupby(["block", "fault", "level", "arm"])[["ac1", "ac3", "rr"]].mean().reset_index()
    tab.to_csv(os.path.join(args.pilot, f"aws_arms{suffix}.csv"), index=False)
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(res.drop(columns=["block"]).to_string(index=False, float_format=lambda v: f"{v:.3g}"))
    for block, df in cache.items():
        if "culprit_cpu" in df:
            c = df.dropna(subset=["culprit_cpu"])
            print(f"{block}: culprit CPU visible in A0 in {(c['culprit_cpu'] > 0.1).sum()}/{len(c)} culprit runs "
                  f"(mean {c['culprit_cpu'].mean():.2f} cores)")


if __name__ == "__main__":
    main()
