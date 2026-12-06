#!/usr/bin/env python3
"""Pilot analysis: does each telemetry arm point to the faulty service?

For every run, a BARO-style ranker scores each (service, metric) series against the pre-fault
baseline, takes each service's highest score, and ranks services. The same ranker runs on every
arm, so differences come only from the telemetry.

Scorers (robust z = |x - baseline median| / baseline IQR, over the fault window):
  v0  max z                       the BARO-style default; first CPU-pilot analysis
  v1  max z + noise floor
  v2  median z
  v3  median z + noise floor      primary scorer, fixed before the network pilot ran
The noise floor stops near-constant baselines (memory, idle counters) from producing huge z for
tiny changes: IQR is raised to at least 5% of |median| and 1% of the metric's typical level.

Outputs, per fault type and intensity: AC@1, AC@3 and MRR for each arm with the primary scorer,
AC@1 under every scorer (sensitivity), and the median z of each metric on the faulty service.

This is a pilot shortcut. The full study runs RCAEval's own baselines on exported cases.

Usage: python3 analyze.py <results dir> [--scorer v0|v1|v2|v3]
"""
import argparse
import json
import os

import numpy as np
import pandas as pd

APP = ["cpu_usage", "mem_bytes", "net_rx_bps", "net_tx_bps"]  # what cAdvisor reports
PSI = ["psi_cpu_some", "psi_cpu_full", "psi_mem_some", "psi_io_some", "throttled_frac"]
NET_COUNTERS = ["tcp_retrans_per_s", "tcp_retrans_ratio"]  # pod netns /proc/net/snmp
SS_POLL = ["ss_rtt_mean_ms", "ss_rtt_max_ms"]  # ss -ti at each 5 s tick, no eBPF
SS_POLL_1S = ["ss1_rtt_mean_ms", "ss1_rtt_max_ms"]  # ss -ti every 1 s (confirmation run)
EBPF_CPU = ["runq_mean_us", "runq_max_us", "runq_slow_per_s", "runq_wait_per_s"]
EBPF_NET = ["ebpf_srtt_mean_us", "ebpf_srtt_max_us", "ebpf_rtx_per_s"]

KERNEL = PSI + NET_COUNTERS
EBPF = EBPF_CPU + EBPF_NET
# The question is whether eBPF adds anything over the best telemetry you can get without it.
ARMS = {
    "A0 app": APP,
    "K kernel counters": KERNEL,
    "S socket polling": SS_POLL,
    "E eBPF": EBPF,
    "A0+K": APP + KERNEL,
    "A0+K+S (no eBPF)": APP + KERNEL + SS_POLL,
    "S1 socket polling 1s": SS_POLL_1S,
    "A0+K+S+S1 (no eBPF, fast polling)": APP + KERNEL + SS_POLL + SS_POLL_1S,
    "A0+E": APP + EBPF,
    "A0+K+S+E (all)": APP + KERNEL + SS_POLL + EBPF,
}
# Kept for older helper scripts.
A0, CHEAP = APP, PSI
SCORERS = {"v0": (False, "max"), "v1": (True, "max"), "v2": (False, "median"), "v3": (True, "median")}
EXCLUDE_SERVICES = {"loadgenerator"}


def load_run(run_dir):
    label_path = os.path.join(run_dir, "label.json")
    metrics_path = os.path.join(run_dir, "metrics.csv")
    if not (os.path.exists(label_path) and os.path.exists(metrics_path)):
        return None
    with open(label_path) as f:
        label = json.load(f)
    df = pd.read_csv(metrics_path)
    df = df[~df["service"].isin(EXCLUDE_SERVICES)]
    wide = df.pivot_table(index="time", columns=["service", "metric"], values="value", aggfunc="mean")
    return label, wide.sort_index()


def robust_scores(wide, inject, end, scorer="v3"):
    """Robust z of each (service, metric) column in the fault window vs the baseline."""
    floor, agg = SCORERS[scorer]
    t = wide.index.to_numpy(dtype=float)
    normal = wide[t < inject]
    fault = wide[(t >= inject) & (t <= end)]
    if len(normal) < 3 or len(fault) < 1:
        return None
    med = normal.median()
    iqr = normal.quantile(0.75) - normal.quantile(0.25)
    if floor:
        metric_level = normal.abs().quantile(0.95).groupby(level="metric").transform("median")
        iqr = np.maximum(iqr, np.maximum(0.05 * med.abs(), 0.01 * metric_level))
    iqr = iqr.where(iqr > 0, 1.0)  # sklearn RobustScaler also falls back to scale 1
    z = ((fault - med) / iqr).abs()
    return (z.max() if agg == "max" else z.median()).fillna(0.0)


def rank_of(scores, metrics, truth):
    cols = scores[scores.index.get_level_values("metric").isin(metrics)]
    if cols.empty:
        return None
    per_service = cols.groupby(level="service").max().sort_values(ascending=False)
    ranked = list(per_service.index)
    return ranked.index(truth) + 1 if truth in ranked else None


def load_runs(root):
    runs = []
    for name in sorted(os.listdir(root)):
        run_dir = os.path.join(root, name)
        if not os.path.isdir(run_dir):
            continue
        loaded = load_run(run_dir)
        if loaded is None:
            continue
        label, wide = loaded
        if not label.get("valid", True):
            print(f"skip {name}: {label.get('invalid_reason', 'marked invalid')}")
            continue
        runs.append((name, label, wide))
    return runs


def evaluate(runs, scorer):
    rows, signal_rows = [], []
    for name, label, wide in runs:
        scores = robust_scores(wide, label["inject_time"], label["end_time"], scorer)
        if scores is None:
            print(f"skip {name}: not enough samples")
            continue
        level = str(label["level"])
        for arm, metrics in ARMS.items():
            rows.append({"run": name, "fault": label["fault"], "level": level, "arm": arm,
                         "rank": rank_of(scores, metrics, label["service"])})
        if label["service"] in scores.index.get_level_values("service"):
            for metric, z in scores.xs(label["service"], level="service").items():
                signal_rows.append({"fault": label["fault"], "level": level, "metric": metric, "z": z})
    res = pd.DataFrame(rows).dropna(subset=["rank"])
    res["ac1"] = (res["rank"] <= 1).astype(float)
    res["ac3"] = (res["rank"] <= 3).astype(float)
    res["rr"] = 1.0 / res["rank"]
    return res, pd.DataFrame(signal_rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default="/pilot/results")
    ap.add_argument("--scorer", default="v3", choices=SCORERS)
    args = ap.parse_args()
    runs = load_runs(args.root)
    if not runs:
        print("No complete runs found.")
        return
    arm_order = list(ARMS)

    res, sig = evaluate(runs, args.scorer)
    summary = (res.groupby(["fault", "level", "arm"])
                  .agg(runs=("run", "nunique"), AC1=("ac1", "mean"), AC3=("ac3", "mean"), MRR=("rr", "mean"))
                  .round(2).reset_index())
    summary["arm"] = pd.Categorical(summary["arm"], arm_order)
    summary = summary.sort_values(["fault", "level", "arm"])
    print(f"\n## Localization accuracy by arm (scorer {args.scorer})\n")
    print(summary.to_string(index=False))
    summary.to_csv(os.path.join(args.root, "summary.csv"), index=False)

    sens = []
    for scorer in SCORERS:
        r, _ = evaluate(runs, scorer) if scorer != args.scorer else (res, None)
        sens.append(r.groupby(["fault", "level", "arm"])["ac1"].mean().rename(scorer))
    sens = pd.concat(sens, axis=1).round(2).reset_index()
    sens["arm"] = pd.Categorical(sens["arm"], arm_order)
    sens = sens.sort_values(["fault", "level", "arm"])
    print("\n## Sensitivity: AC@1 under each scorer\n")
    print(sens.to_string(index=False))
    sens.to_csv(os.path.join(args.root, "sensitivity.csv"), index=False)

    if not sig.empty:
        table = sig.groupby(["fault", "level", "metric"])["z"].median().unstack("metric").round(1)
        order = [m for m in APP + KERNEL + SS_POLL + SS_POLL_1S + EBPF if m in table.columns]
        print(f"\n## Median robust z on the faulty service (scorer {args.scorer}; bigger = moved more)\n")
        print(table[order].T.to_string())
        table[order].to_csv(os.path.join(args.root, "signals.csv"))

    print("\nPilot question: does E beat K and S, and does A0+K+S+E beat A0+K+S (the best without eBPF)?")


if __name__ == "__main__":
    main()
