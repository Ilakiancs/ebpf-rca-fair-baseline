#!/usr/bin/env python3
"""Exploratory (added after review): single-metric ranks for steady delay on the AWS blocks.

For Blocks R, N and X at 5 s windows, the MRR of the victim and the number of runs ranked first for each
RTT metric alone (polled ss at 5 s and 1 s, eBPF srtt), as computed by aws.per_run.
Writes results-aws/delay_metrics.csv.
Usage: python3 aws_delay_metrics.py [pilot dir]
"""
import os
import sys
import warnings

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aws  # noqa: E402

warnings.filterwarnings("ignore")
root = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
rows = []
for block in ["results-aws", "results-aws-ns", "results-aws-x"]:
    df, _ = aws.per_run(os.path.join(root, block), 5.0)
    d = df[df["fault"] == "delay"]
    for m in ["ss_rtt_mean_ms", "ss_rtt_max_ms", "ss1_rtt_mean_ms", "ss1_rtt_max_ms", "ebpf_srtt_mean_us",
              "ebpf_srtt_max_us"]:
        rows.append({"block": block, "metric": m, "runs": len(d), "mrr": d[m].mean(), "first": int((d[m] == 1).sum())})
out = pd.DataFrame(rows)
out.to_csv(os.path.join(root, "results-aws", "delay_metrics.csv"), index=False)
print(out.pivot(index="metric", columns="block", values="mrr").round(2).to_string())
