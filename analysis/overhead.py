#!/usr/bin/env python3
"""Analyses the overhead experiment as pre-registered in results-overhead/PREREG.md.

Usage: python3 overhead.py <results-overhead dir> [--tex <table path>]
"""
import argparse
import glob
import json
import os

import numpy as np
import pandas as pd
from scipy import stats

MODES = ["none", "counters", "ss5", "ss1", "ebpf"]
LABEL = {"none": "None (baseline)", "counters": "Counters (PSI, \\texttt{cpu.stat}, \\texttt{snmp}), 5\\,s",
         "ss5": "\\texttt{ss} polling, 5\\,s", "ss1": "\\texttt{ss} polling, 1\\,s", "ebpf": "eBPF probes (bpftrace)"}


def load(root):
    rows = []
    for path in sorted(glob.glob(os.path.join(root, "*", "run.json"))):
        run = json.load(open(path))
        c = run["cost"]
        w = c["window_s"]
        lat = pd.read_csv(os.path.join(os.path.dirname(path), "latency.txt"), sep=" ", names=["s", "code"])
        ok = lat[lat.code == 200].s * 1000
        rows.append({
            "mode": run["mode"], "repeat": run["repeat"],
            "src_cpu_pct": 100 * (c["user_s"] + c["sys_s"]) / w,
            "bpf_cpu_pct": 100 * c.get("bpf_run_ns", 0) / 1e9 / w,
            "bpf_events_s": c.get("bpf_run_cnt", 0) / w,
            "ns_per_event": c["bpf_run_ns"] / c["bpf_run_cnt"] if c.get("bpf_run_cnt") else np.nan,
            "node_busy_pct": 100 * run["node_busy_frac"],
            "p50_ms": ok.quantile(0.5), "p99_ms": ok.quantile(0.99),
            "errors": int((lat.code != 200).sum()), "requests": len(lat),
        })
    return pd.DataFrame(rows)


def ci(x):
    x = np.asarray(x, float)
    m = x.mean()
    h = stats.t.ppf(0.975, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x)) if len(x) > 1 else np.nan
    return m, h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--tex")
    a = ap.parse_args()
    df = load(a.root)
    print(df.groupby("mode").size().reindex(MODES).to_string(), "\n")
    df["total_cpu_pct"] = df.src_cpu_pct + df.bpf_cpu_pct
    base = df[df["mode"] == "none"]
    out, lines = [], []
    for m in MODES:
        d = df[df["mode"] == m]
        if d.empty:
            continue
        r = {"mode": m, "n": len(d)}
        for col in ("src_cpu_pct", "bpf_cpu_pct", "total_cpu_pct", "bpf_events_s", "ns_per_event", "node_busy_pct", "p50_ms", "p99_ms"):
            r[col], r[col + "_ci"] = ci(d[col])
        if m != "none":
            r["node_busy_p"] = stats.ttest_ind(d.node_busy_pct, base.node_busy_pct, equal_var=False).pvalue
            r["p50_p"] = stats.mannwhitneyu(d.p50_ms, base.p50_ms).pvalue
            r["p99_p"] = stats.mannwhitneyu(d.p99_ms, base.p99_ms).pvalue
        r["errors"] = int(d.errors.sum())
        out.append(r)
    res = pd.DataFrame(out).set_index("mode")
    pd.set_option("display.width", 200)
    print(res.round(3).T.to_string())
    res.to_csv(os.path.join(a.root, "summary.csv"))

    if a.tex:
        def f(m, col, fmt="{:.2f}"):
            v, h = res.loc[m, col], res.loc[m, col + "_ci"]
            return (fmt + " $\\pm$ " + fmt).format(v, h)
        t = [r"\begin{tabular}{@{}lccc@{}}", r"\toprule",
             r"Source & CPU, user space & CPU, BPF programs & Node busy \\",
             r" & (\% of a core) & (\% of a core) & (\% of 6 cores) \\", r"\midrule"]
        for m in MODES:
            if m not in res.index:
                continue
            bpf = f(m, "bpf_cpu_pct") if m == "ebpf" else "--"
            t.append(f"{LABEL[m]} & {f(m, 'src_cpu_pct')} & {bpf} & {f(m, 'node_busy_pct', '{:.1f}')} \\\\")
        t += [r"\bottomrule", r"\end{tabular}"]
        with open(a.tex, "w") as fh:
            fh.write("\n".join(t) + "\n")
        e = res.loc["ebpf"]
        with open(os.path.join(os.path.dirname(a.tex), "overhead_numbers.tex"), "w") as fh:
            fh.write(f"\\newcommand{{\\bpfEventsK}}{{{e.bpf_events_s / 1000:.0f}}}\n"
                     f"\\newcommand{{\\bpfNsPerEvent}}{{{e.ns_per_event:.0f}}}\n")


if __name__ == "__main__":
    main()
