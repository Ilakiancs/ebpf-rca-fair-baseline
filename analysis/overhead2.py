#!/usr/bin/env python3
"""Analyses cost experiment 2 as pre-registered in results-overhead2/PREREG.md.

Primary outcome: total source CPU in % of one core = (user + sys of the source) / window, plus the
in-kernel BPF program run time / window for the eBPF modes.
  H1a/H1b  sockdiag1 < ss1        (12 / 92 pods)   one-sided Welch t-tests,
  H2a/H2b  ebpf_core < ebpf       (12 / 92 pods)   Holm over the four at alpha = 0.05
  Q1       ratios sockdiag1 / ebpf_core and sockdiag5 / ebpf_core, bootstrap 95% CI over repeats
  Q2       marginal cost per idle pod, (cost at 92 pods - cost at 12 pods) / 80, bootstrap 95% CI
Secondary: node busy and frontend latency (p50, p99) minus `none` at the same pod count.

Usage: python3 overhead2.py <results-overhead2 dir> [--tex <table path>]
"""
import argparse
import glob
import json
import os

import numpy as np
import pandas as pd
from scipy import stats

MODES = ["none", "counters", "ss5", "ss1", "sockdiag5", "sockdiag1", "ebpf", "ebpf_core"]
LABEL = {"none": "None (baseline)", "counters": "Counters (PSI, \\texttt{cpu.stat}, \\texttt{snmp}), 5\\,s",
         "ss5": "\\texttt{ss} polling, 5\\,s", "ss1": "\\texttt{ss} polling, 1\\,s",
         "sockdiag5": "sock\\_diag poller, 5\\,s", "sockdiag1": "sock\\_diag poller, 1\\,s",
         "ebpf": "eBPF, bpftrace", "ebpf_core": "eBPF, CO-RE (libbpf)"}
TESTS = [("H1a", "sockdiag1", "ss1", 0), ("H1b", "sockdiag1", "ss1", 80),
         ("H2a", "ebpf_core", "ebpf", 0), ("H2b", "ebpf_core", "ebpf", 80)]
B = 10000


def load(root):
    rows = []
    for path in sorted(glob.glob(os.path.join(root, "*", "run.json"))):
        run = json.load(open(path))
        c = run["cost"]
        w = c["window_s"]
        lat = pd.read_csv(os.path.join(os.path.dirname(path), "latency.txt"), sep=" ", names=["s", "code"])
        ok = lat[lat.code == 200].s * 1000
        src = 100 * (c["user_s"] + c["sys_s"]) / w
        bpf = 100 * c.get("bpf_run_ns", 0) / 1e9 / w
        rows.append({"mode": run["mode"], "idle": run["idle_pods"], "pods": run["pods"], "repeat": run["repeat"],
                     "src_cpu_pct": src, "bpf_cpu_pct": bpf, "total_cpu_pct": src + bpf,
                     "node_busy_pct": 100 * run["node_busy_frac"],
                     "p50_ms": ok.quantile(0.5), "p99_ms": ok.quantile(0.99),
                     "errors": int((lat.code != 200).sum())})
    return pd.DataFrame(rows)


def ci(x):
    x = np.asarray(x, float)
    h = stats.t.ppf(0.975, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x)) if len(x) > 1 else np.nan
    return x.mean(), h


def holm(ps):
    ps = np.asarray(ps, float)
    adj, running = np.empty_like(ps), 0.0
    for i, j in enumerate(np.argsort(ps)):
        running = max(running, (len(ps) - i) * ps[j])
        adj[j] = min(1.0, running)
    return adj


def boot_mean(rng, x):
    x = np.asarray(x, float)
    return x[rng.integers(len(x), size=(B, len(x)))].mean(axis=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--tex")
    a = ap.parse_args()
    df = load(a.root)
    print(df.groupby(["idle", "mode"]).size().unstack(0).reindex(MODES).to_string(), "\n")
    cost = lambda m, i: df[(df["mode"] == m) & (df["idle"] == i)]["total_cpu_pct"]  # noqa: E731

    rows = []
    for (idle, m), d in df.groupby(["idle", "mode"]):
        base = df[(df["mode"] == "none") & (df["idle"] == idle)]
        r = {"idle": idle, "mode": m, "n": len(d)}
        for col in ("src_cpu_pct", "bpf_cpu_pct", "total_cpu_pct", "node_busy_pct", "p50_ms", "p99_ms"):
            r[col], r[col + "_ci"] = ci(d[col])
        for col in ("node_busy_pct", "p50_ms", "p99_ms"):
            r[col + "_vs_none"] = d[col].mean() - base[col].mean()
        r["errors"] = int(d["errors"].sum())
        rows.append(r)
    summ = pd.DataFrame(rows)
    summ["order"] = summ["mode"].map(MODES.index)
    summ = summ.sort_values(["idle", "order"]).drop(columns="order")
    summ.to_csv(os.path.join(a.root, "summary.csv"), index=False)
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(summ[["idle", "mode", "n", "total_cpu_pct", "total_cpu_pct_ci", "bpf_cpu_pct", "node_busy_pct_vs_none",
                    "p50_ms_vs_none", "p99_ms_vs_none", "errors"]].to_string(index=False, float_format=lambda v: f"{v:.3g}"))

    t = []
    for tid, x, y, idle in TESTS:
        cx, cy = cost(x, idle), cost(y, idle)
        p = stats.ttest_ind(cx, cy, equal_var=False, alternative="less").pvalue
        t.append({"test": tid, "a": x, "b": y, "idle": idle, "mean_a": cx.mean(), "mean_b": cy.mean(), "p": p})
    t = pd.DataFrame(t)
    t["p_holm"] = holm(t["p"])
    t["confirmed"] = t["p_holm"] < 0.05
    print("\n" + t.to_string(index=False, float_format=lambda v: f"{v:.3g}"))

    rng = np.random.default_rng(1)
    q = []
    for idle in (0, 80):
        ec = boot_mean(rng, cost("ebpf_core", idle))
        for num in ("sockdiag1", "sockdiag5", "ss1", "ebpf"):
            r = boot_mean(rng, cost(num, idle)) / ec
            q.append({"q": "Q1", "what": f"{num} / ebpf_core", "idle": idle,
                      "est": cost(num, idle).mean() / cost("ebpf_core", idle).mean(),
                      "lo": np.percentile(r, 2.5), "hi": np.percentile(r, 97.5)})
    for m in MODES:
        if m == "none":
            continue
        d = (boot_mean(rng, cost(m, 80)) - boot_mean(rng, cost(m, 0))) / 80
        q.append({"q": "Q2", "what": f"{m}: % of a core per idle pod", "idle": "",
                  "est": (cost(m, 80).mean() - cost(m, 0).mean()) / 80,
                  "lo": np.percentile(d, 2.5), "hi": np.percentile(d, 97.5)})
    q = pd.DataFrame(q)
    print("\n" + q.to_string(index=False, float_format=lambda v: f"{v:.4g}"))
    t.to_csv(os.path.join(a.root, "tests.csv"), index=False)
    q.to_csv(os.path.join(a.root, "questions.csv"), index=False)

    if a.tex:
        s = summ.set_index(["mode", "idle"])
        f = lambda m, i, col, fmt="{:.2f}": (fmt + " $\\pm$ " + fmt).format(s.loc[(m, i), col], s.loc[(m, i), col + "_ci"])  # noqa: E731
        lines = [r"\begin{tabular}{@{}lcccc@{}}", r"\toprule",
                 r" & \multicolumn{2}{c}{Source CPU (\% of a core)} & \multicolumn{2}{c}{Node busy vs.\ none (pp)} \\",
                 r"\cmidrule(lr){2-3}\cmidrule(l){4-5}",
                 r"Source & 12 pods & 92 pods & 12 pods & 92 pods \\", r"\midrule"]
        for m in MODES[1:]:
            lines.append(f"{LABEL[m]} & {f(m, 0, 'total_cpu_pct')} & {f(m, 80, 'total_cpu_pct')} & "
                         f"${s.loc[(m, 0), 'node_busy_pct_vs_none']:+.1f}$ & ${s.loc[(m, 80), 'node_busy_pct_vs_none']:+.1f}$ \\\\")
        lines += [r"\bottomrule", r"\end{tabular}"]
        with open(a.tex, "w") as fh:
            fh.write("% Generated by analysis/overhead2.py; do not edit by hand.\n" + "\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
