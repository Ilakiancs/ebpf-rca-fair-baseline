#!/usr/bin/env python3
"""Exploratory follow-ups to the cost-scaling test (not pre-registered; see results-aws-scale/RESULTS.md).

  1. Per mode and pod count: mean source CPU, and the change in node utilisation and frontend p50/p99
     latency relative to no collection at the same pod count.
  2. For the sock_diag poller, here and in cost experiment 2: completed polls per run and kernel plus
     user CPU per pod per poll (ms), to see whether the 1 s poller keeps its interval.
  3. Per-pod cost from 0 to 100 idle pods only, before the 1 s pollers saturate a core.

Writes <root>/explore.csv and <root>/sockdiag_polls.csv.
Usage: python3 scaling_explore.py <results-aws-scale dir> [<results-overhead2 dir>]
"""
import glob
import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import overhead2 as oh  # noqa: E402


def polls(root):
    rows = []
    for f in sorted(glob.glob(os.path.join(root, "20*", "cost.json"))):
        c = json.load(open(f))
        if not c.get("mode", "").startswith("sockdiag") or not c.get("polls"):
            continue
        cpu = c["user_s"] + c["sys_s"]
        rows.append({"dir": os.path.basename(root), "mode": c["mode"], "pods": c["pods"], "polls": c["polls"],
                     "ms_per_pod_poll": cpu / c["polls"] / c["pods"] * 1000, "sys_frac": c["sys_s"] / cpu})
    return pd.DataFrame(rows)


def main():
    root = sys.argv[1]
    df = oh.load(root)
    cols = ["total_cpu_pct", "node_busy_pct", "p50_ms", "p99_ms"]
    g = df.groupby(["mode", "idle"])[cols].mean()
    base = g.xs("none", level="mode")
    for c in ["node_busy_pct", "p50_ms", "p99_ms"]:
        g[c + "_vs_none"] = g[c] - base[c].reindex(g.index.get_level_values("idle")).values
    g = g.drop(columns=["node_busy_pct", "p50_ms", "p99_ms"]).reset_index()
    early = (g[g["idle"] == 100].set_index("mode")["total_cpu_pct"]
             - g[g["idle"] == 0].set_index("mode")["total_cpu_pct"]) / 100
    g["per_pod_0_100"] = g["mode"].map(early)
    g.to_csv(os.path.join(root, "explore.csv"), index=False)
    with pd.option_context("display.width", 200):
        print(g.round(4).to_string(index=False))

    p = pd.concat([polls(r) for r in sys.argv[1:]])
    s = p.groupby(["dir", "mode", "pods"]).agg(runs=("polls", "size"), polls_min=("polls", "min"),
                                               polls_max=("polls", "max"), ms_per_pod_poll=("ms_per_pod_poll", "mean"),
                                               sys_frac=("sys_frac", "mean")).reset_index()
    s.to_csv(os.path.join(root, "sockdiag_polls.csv"), index=False)
    print("\n" + s.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
