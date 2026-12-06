#!/usr/bin/env python3
"""Exploratory: can a different way of combining metrics avoid telemetry dilution?

The main ranker gives each service its largest robust z over all metrics in the arm (max). With
more metrics, an innocent service is more likely to have one metric with a large z, so adding a
source can hide a perfect signal. Three aggregators, fixed before any of them was run:

  max    the main analysis: max z over the arm's metrics
  xsvc   per metric, standardise z across services (median, MAD; scale at least 1), then max.
         A metric that moves on every service, or is noisy everywhere, stops dominating.
  fam    per source family (application, PSI, TCP counters, 5 s polling, 1 s polling, eBPF CPU,
         eBPF network), take max z, standardise across services as in xsvc, then max over
         families. Adding a source adds one competitor rather than one per metric.

All use the primary scorer (v3) for the per-series z. The question for each aggregator is whether
a combined arm does at least as well as the best arm it contains.

Usage: python3 aggregators.py <results dir> [...]
Writes <results dir>/aggregators.csv.
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze import (APP, ARMS, EBPF_CPU, EBPF_NET, NET_COUNTERS, PSI, SS_POLL,  # noqa: E402
                     SS_POLL_1S, load_runs, robust_scores)

FAMILIES = {"app": APP, "psi": PSI, "tcp": NET_COUNTERS, "ss5": SS_POLL, "ss1": SS_POLL_1S,
            "ebpf_cpu": EBPF_CPU, "ebpf_net": EBPF_NET}
FAMILY_OF = {m: f for f, ms in FAMILIES.items() for m in ms}
AGGREGATORS = ["max", "xsvc", "fam"]


def standardise_across_services(z):
    """z: DataFrame, rows = services, columns = metrics or families."""
    med = z.median(axis=0)
    mad = 1.4826 * (z - med).abs().median(axis=0)
    return (z - med) / np.maximum(mad, 1.0)


def service_scores(scores, metrics, how):
    cols = scores[scores.index.get_level_values("metric").isin(metrics)]
    if cols.empty:
        return None
    z = cols.unstack("metric").fillna(0.0)  # rows = services
    if how == "max":
        return z.max(axis=1)
    if how == "xsvc":
        return standardise_across_services(z).max(axis=1)
    if how == "fam":
        fam = z.T.groupby(z.columns.map(FAMILY_OF)).max().T
        return standardise_across_services(fam).max(axis=1)
    raise ValueError(how)


def rank(per_service, truth):
    # Ties are broken pessimistically: the true service ranks below every service it ties with.
    if truth not in per_service.index:
        return None
    s = per_service.fillna(-np.inf)
    return int((s > s[truth]).sum() + (s == s[truth]).sum())


def evaluate(root):
    rows = []
    for name, label, wide in load_runs(root):
        scores = robust_scores(wide, label["inject_time"], label["end_time"], "v3")
        if scores is None:
            continue
        for arm, metrics in ARMS.items():
            for how in AGGREGATORS:
                per = service_scores(scores, metrics, how)
                if per is None:
                    continue
                r = rank(per, label["service"])
                if r is None:
                    continue
                rows.append({"run": name, "fault": label["fault"], "level": str(label["level"]),
                             "arm": arm, "aggregator": how, "rank": r})
    res = pd.DataFrame(rows)
    res["ac1"] = (res["rank"] <= 1).astype(float)
    res["rr"] = 1.0 / res["rank"]
    return res


def main():
    for root in sys.argv[1:]:
        res = evaluate(root)
        res.to_csv(os.path.join(root, "aggregators.csv"), index=False)
        t = res.pivot_table(index=["fault", "level", "arm"], columns="aggregator", values="ac1")
        t = t[AGGREGATORS].round(2)
        print(f"\n## {root}: AC@1 by aggregator (scorer v3, ties broken pessimistically)\n")
        print(t.to_string())


if __name__ == "__main__":
    main()
