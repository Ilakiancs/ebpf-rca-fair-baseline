"""Exploratory follow-up to Block Q (results-aws-active), written after the registered analysis.

Nothing here was pre-registered; every p-value is uncorrected and descriptive.

A. Leave-one-victim-out detail for A1, A2 and B1 in 1 s windows: the p-value with each victim dropped.
B. A1, A2 and B1 per burst level and per victim group, 1 s windows.
C. Traffic per victim in the baseline (before injection), from the raw 1 s ticks: the share of ticks in
   which eBPF saw no segment (value 0), in which the active-only 100 ms arm found no active socket, and
   in which the all-sockets 100 ms arm repeated its previous value.
D. 5 s windows: eBPF against all-sockets polling every 100 ms (Block P's primary comparison), on these runs.

Usage: python analysis/activepoll_explore.py <pilot dir>   (writes results-aws-active/explore.txt)
"""
import io
import json
import os
import sys
from contextlib import redirect_stdout

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import activepoll as ap  # noqa: E402
import aws  # noqa: E402
import fastpoll as fp  # noqa: E402

PAIRS = [("A1", "sda100_rtt_max_ms", "ebpf_srtt_max_us", "noninf"),
         ("A2", "sda100_rtt_max_ms", "sd100_rtt_max_ms", "sup"),
         ("B1", "ebpf_srtt_max_us", "sd100_rtt_max_ms", "sup")]


def runs(root, window):
    aws.ARMS = {**aws.ARMS, **fp.FAST_ARMS, **ap.ACTIVE_ARMS}
    aws.windowed = ap.windowed
    with redirect_stdout(io.StringIO()):
        df, _ = aws.per_run(root, window)
    df = df[df["fault"] == "bdelay"].copy()
    df["group"] = np.where(df["victim"].isin(ap.OLD_VICTIMS), "Block P victims", "new victims")
    return df


def p_one(g, a, b, kind):
    x = g[a] - g[b] + (fp.MARGIN if kind == "noninf" else 0.0)
    return wilcoxon(x, zero_method="zsplit", alternative="greater").pvalue if (x != 0).any() else np.nan


def traffic(root):
    rows = []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if not os.path.exists(os.path.join(d, "label.json")):
            continue
        with open(os.path.join(d, "label.json")) as f:
            label = json.load(f)
        m = pd.read_csv(aws.metrics_path(d))
        v = m[(m["service"] == label["service"]) & (m["time"] < label["inject_time"])]
        w = v.pivot_table(index="time", columns="metric", values="value", aggfunc="max")
        sd = w["sd100_rtt_max_ms"].dropna()
        rows.append({"victim": label["service"],
                     "ebpf_zero": (w["ebpf_srtt_max_us"].fillna(0) == 0).mean(),
                     "sda100_zero": (w["sda100_rtt_max_ms"].fillna(0) == 0).mean(),
                     "sd100_repeat": (sd.diff() == 0).iloc[1:].mean()})
    return pd.DataFrame(rows).groupby("victim").mean().round(2)


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    block = os.path.join(root, ap.BLOCK)
    w1, w5 = runs(block, 1.0), runs(block, 5.0)
    out = io.StringIO()
    with redirect_stdout(out):
        print("Exploratory, not pre-registered; p-values uncorrected.\n")
        print("A. Leave-one-victim-out, 1 s windows: p with each victim dropped")
        lo = pd.DataFrame({t: {v: p_one(w1[w1["victim"] != v], a, b, k) for v in sorted(w1["victim"].unique())}
                           for t, a, b, k in PAIRS})
        print(lo.map(lambda x: f"{x:.3g}").to_string(), "\n")
        print("B. Per level and victim group, 1 s windows: mean RR of a and b, p")
        rows = []
        for col in ["level", "group"]:
            for key, g in w1.groupby(col):
                for t, a, b, k in PAIRS:
                    rows.append({"by": key, "test": t, "n": len(g), "rr_a": g[a].mean(), "rr_b": g[b].mean(),
                                 "p": p_one(g, a, b, k)})
        print(pd.DataFrame(rows).round(3).to_string(index=False), "\n")
        print("C. Victim traffic in the baseline, share of 1 s ticks (mean over runs)")
        print(traffic(block).to_string(), "\n")
        print("D. 5 s windows, eBPF against all-sockets 100 ms polling")
        for t, a, b, k in [("D-sup", "ebpf_srtt_max_us", "sd100_rtt_max_ms", "sup"),
                           ("D-noninf", "sd100_rtt_max_ms", "ebpf_srtt_max_us", "noninf")]:
            r = fp.test(w5, t, a, b, k)
            print(f"{t}: {a} {r['rr_a']:.3f} vs {b} {r['rr_b']:.3f}, p {r['p']:.3g}, "
                  f"mixed {r['mixed']:.3f} [{r['mixed_lo']:.3f}, {r['mixed_hi']:.3f}], LOVO max p {r['lovo_max_p']:.3g}")
    text = out.getvalue()
    print(text)
    with open(os.path.join(block, "explore.txt"), "w") as f:
        f.write(text)


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    main()
