#!/usr/bin/env python3
"""Exploratory (results-aws/PREREG.md): the AWS contrasts under the RCAEval rankers.

Reads <block>/baselines.csv, written by `baselines.py <block> --aws` (1 s rows), and for each contrast
of aws.py and each method reports AC@1 of both arms, wins/ties/losses of arm a in reciprocal rank,
the mean difference and a two-sided Wilcoxon p (uncorrected). Writes results-aws/aws_generality.csv.
Usage: python3 aws_generality.py [pilot dir]
"""
import os
import sys

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aws  # noqa: E402

root = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
rows = []
for tid, block, fault, a, b, kind in aws.TESTS:
    path = os.path.join(root, block, "baselines.csv")
    if "_" in a or not os.path.exists(path):  # metric-level contrasts (R5) have no ranker equivalent
        continue
    res = pd.read_csv(path, dtype={"level": str})
    res = res[(res["fault"] == fault) & (res["status"] == "ok")]
    for method, d in res.groupby("method"):
        w = d.pivot_table(index="run", columns="arm", values="rank")
        if a not in w or b not in w:
            continue
        w = w[[a, b]].dropna()
        ra, rb = 1 / w[a], 1 / w[b]
        diff = ra - rb
        p = wilcoxon(diff, zero_method="zsplit").pvalue if (diff != 0).any() else 1.0
        rows.append({"test": tid, "method": method, "n": len(w), "ac1_a": (w[a] <= 1).mean(),
                     "ac1_b": (w[b] <= 1).mean(), "wins": int((diff > 0).sum()), "ties": int((diff == 0).sum()),
                     "losses": int((diff < 0).sum()), "diff": diff.mean(), "p": p})
out = pd.DataFrame(rows)
out.to_csv(os.path.join(root, "results-aws", "aws_generality.csv"), index=False)
with pd.option_context("display.width", 200):
    print(out.to_string(index=False, float_format=lambda v: f"{v:.3g}"))
