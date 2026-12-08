#!/usr/bin/env python3
"""Analyses the traffic-rate and hash-table test as pre-registered in results-aws-traffic/PREREG.md.

Part A (A/): cost of each mode against the event rate of the in-cluster traffic.
  The event rate of a load level is the mean BPF program run count per second of the CO-RE collector's
  runs at that level (kevents/s). Every mode's cost (% of one core, including BPF run time) is regressed
  on it by OLS over all its runs.
  H1  the CO-RE collector's cost grows with the event rate: slope > 0, one-sided t-test
  H2  at the highest load level the CO-RE collector costs less than the 1 s sock_diag poller:
      one-sided Welch t-test on the run costs
  Q1  slope (% of a core per 1k events/s) and intercept per mode, 95% CIs
  Q2  crossover event rates at which the CO-RE collector costs as much as sock_diag at 1 s and at 5 s,
      from the fitted lines; bootstrap 95% interval (runs resampled within mode and level); undefined if
      the lines do not cross at a positive rate
  Q3  BPF run time per event (ns) of the CO-RE collector and of bpftrace, mean and 95% CI, against the
      0.9 us of the first cost experiment
Part B (B/): kernel time of the sock_diag poller per pod per poll, with a shared TCP hash table and with
  one table per namespace.
  H3  the per-namespace tables lower it: OLS log(ms per pod per poll) ~ table + mode, one-sided t-test of
      the table coefficient < 0; reported as the ratio of geometric means with 95% CI
H1-H3 are Holm-corrected, alpha = 0.05.

Needs numpy, pandas, scipy and statsmodels.
Usage: python3 traffic.py <results-aws-traffic dir> [--tex <table path>]
"""
import argparse
import glob
import json
import os

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf
from scipy import stats

B = 5000
MODES = ["none", "counters", "ss5", "ss1", "sockdiag5", "sockdiag1", "ebpf", "ebpf_core"]
LABEL = {"counters": "Counters (PSI, \\texttt{cpu.stat}, \\texttt{snmp}), 5\\,s",
         "ss5": "\\texttt{ss} polling, 5\\,s", "ss1": "\\texttt{ss} polling, 1\\,s",
         "sockdiag5": "sock\\_diag poller, 5\\,s", "sockdiag1": "sock\\_diag poller, 1\\,s",
         "ebpf": "eBPF, bpftrace", "ebpf_core": "eBPF, CO-RE (libbpf)"}


def load(part_dir):
    rows = []
    for path in sorted(glob.glob(os.path.join(part_dir, "*", "run.json"))):
        run = json.load(open(path))
        c = run["cost"]
        w = c["window_s"]
        src = 100 * (c["user_s"] + c["sys_s"]) / w
        bpf = 100 * c.get("bpf_run_ns", 0) / 1e9 / w
        row = {k: v for k, v in run.items() if k != "cost"}
        row.update(src_cpu_pct=src, bpf_cpu_pct=bpf, total_cpu_pct=src + bpf,
                   bpf_ev_s=c.get("bpf_run_cnt", np.nan) / w if "bpf_run_cnt" in c else np.nan,
                   ns_per_event=c["bpf_run_ns"] / c["bpf_run_cnt"] if c.get("bpf_run_cnt") else np.nan,
                   ms_per_pod_poll=1000 * (c["user_s"] + c["sys_s"]) / c["polls"] / c["pods"]
                   if c.get("polls") and c.get("pods") else np.nan)
        rows.append(row)
    return pd.DataFrame(rows)


def ols(d):
    fit = smf.ols("total_cpu_pct ~ kev", d).fit()
    return fit


def crossover(d, a, b):
    """Event rate (kevents/s) at which modes a and b cost the same, from their fitted lines."""
    fa, fb = ols(d[d["mode"] == a]).params, ols(d[d["mode"] == b]).params
    ds = fa["kev"] - fb["kev"]
    if ds == 0:
        return np.nan
    x = (fb["Intercept"] - fa["Intercept"]) / ds
    return x if x > 0 else np.nan


def holm(ps):
    ps = np.asarray(ps, float)
    adj, running = np.empty_like(ps), 0.0
    for i, j in enumerate(np.argsort(ps)):
        running = max(running, (len(ps) - i) * ps[j])
        adj[j] = min(1.0, running)
    return adj


def part_a(a):
    lev = a[a["mode"] == "ebpf_core"].groupby("qps")["bpf_ev_s"].mean() / 1000
    a = a.assign(kev=a["qps"].map(lev))
    q1 = []
    for m in MODES:
        d = a[a["mode"] == m]
        if len(d) < 3:
            continue
        f = ols(d)
        lo, hi = f.conf_int().loc["kev"]
        ilo, ihi = f.conf_int().loc["Intercept"]
        q1.append({"mode": m, "n": len(d), "intercept": f.params["Intercept"], "int_lo": ilo, "int_hi": ihi,
                   "slope_per_kev": f.params["kev"], "slope_lo": lo, "slope_hi": hi})
    q1 = pd.DataFrame(q1)
    e = ols(a[a["mode"] == "ebpf_core"])
    h1_p = e.pvalues["kev"] / 2 if e.params["kev"] > 0 else 1 - e.pvalues["kev"] / 2
    top = a["qps"].max()
    ce = a[(a["mode"] == "ebpf_core") & (a["qps"] == top)]["total_cpu_pct"]
    cs = a[(a["mode"] == "sockdiag1") & (a["qps"] == top)]["total_cpu_pct"]
    h2 = stats.ttest_ind(ce, cs, equal_var=False, alternative="less")
    tests = [{"test": "H1", "what": "slope(ebpf_core) > 0", "estimate": e.params["kev"], "p": h1_p},
             {"test": "H2", "what": f"ebpf_core < sockdiag1 at {top} req/s", "estimate": ce.mean() - cs.mean(),
              "p": h2.pvalue}]
    rng = np.random.default_rng(1)
    q2 = []
    for other in ["sockdiag1", "sockdiag5"]:
        d = a[a["mode"].isin(["ebpf_core", other])]
        est = crossover(d, "ebpf_core", other)
        cells = [g for _, g in d.groupby(["mode", "qps"])]
        bs = []
        for _ in range(B):
            s = pd.concat([g.iloc[rng.integers(len(g), size=len(g))] for g in cells])
            bs.append(crossover(s, "ebpf_core", other))
        bs = np.array(bs, float)
        lo, hi = np.nanpercentile(bs, [2.5, 97.5]) if np.isfinite(bs).mean() > 0.5 else (np.nan, np.nan)
        q2.append({"vs": other, "crossover_kev": est, "lo": lo, "hi": hi, "boot_defined": np.isfinite(bs).mean()})
    q3 = []
    for m in ["ebpf_core", "ebpf"]:
        x = a[a["mode"] == m]["ns_per_event"].dropna()
        h = stats.t.ppf(0.975, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x))
        q3.append({"mode": m, "n": len(x), "ns_per_event": x.mean(), "lo": x.mean() - h, "hi": x.mean() + h})
    return a, lev, q1, tests, pd.DataFrame(q2), pd.DataFrame(q3)


def part_b(b):
    b = b.dropna(subset=["ms_per_pod_poll"]).assign(child=lambda d: (d["cond"] == "child").astype(int),
                                                     y=lambda d: np.log(d["ms_per_pod_poll"]))
    f = smf.ols("y ~ child + C(mode)", b).fit()
    coef, (lo, hi) = f.params["child"], f.conf_int().loc["child"]
    p = f.pvalues["child"] / 2 if coef < 0 else 1 - f.pvalues["child"] / 2
    summ = b.groupby(["cond", "mode"])["ms_per_pod_poll"].agg(["size", "mean", "std"]).reset_index()
    return summ, {"test": "H3", "what": "per-namespace tables lower ms per pod per poll", "estimate": np.exp(coef),
                  "lo": np.exp(lo), "hi": np.exp(hi), "p": p}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--tex")
    args = ap.parse_args()
    a = load(os.path.join(args.root, "A"))
    b = load(os.path.join(args.root, "B"))
    print(a.groupby(["mode", "qps"]).size().unstack().reindex(MODES).to_string(), "\n")
    a, lev, q1, tests, q2, q3 = part_a(a)
    print("event rate per level (kevents/s, CO-RE run count):", lev.round(1).to_dict())
    print("context switches per level (k/s):", (a.groupby("qps")["ctxt_per_s"].mean() / 1000).round(1).to_dict(), "\n")
    print(q1.to_string(index=False, float_format=lambda v: f"{v:.4g}"))
    summ, h3 = part_b(b) if len(b) else (pd.DataFrame(), None)
    if h3:
        tests.append(h3)
    t = pd.DataFrame(tests)
    t["p_holm"] = holm(t["p"])
    t["confirmed"] = t["p_holm"] < 0.05
    print("\n" + t.to_string(index=False, float_format=lambda v: f"{v:.3g}"))
    print("\nQ2 crossover (kevents/s):\n" + q2.to_string(index=False, float_format=lambda v: f"{v:.4g}"))
    print("\nQ3 BPF run time per event (ns):\n" + q3.to_string(index=False, float_format=lambda v: f"{v:.4g}"))
    if len(summ):
        print("\nPart B, ms per pod per poll:\n" + summ.to_string(index=False, float_format=lambda v: f"{v:.4g}"))
    mean = a.groupby(["mode", "qps"])["total_cpu_pct"].mean().unstack()
    q1.to_csv(os.path.join(args.root, "slopes.csv"), index=False)
    t.to_csv(os.path.join(args.root, "tests.csv"), index=False)
    q2.to_csv(os.path.join(args.root, "crossover.csv"), index=False)
    q3.to_csv(os.path.join(args.root, "ns_per_event.csv"), index=False)
    mean.to_csv(os.path.join(args.root, "cost_by_level.csv"))
    if len(summ):
        summ.to_csv(os.path.join(args.root, "ehash.csv"), index=False)
    if args.tex:
        levels = sorted(a["qps"].unique())
        sl = q1.set_index("mode")
        lines = ["% Generated by analysis/traffic.py; do not edit by hand.",
                 "\\begin{tabular}{@{}l" + "c" * len(levels) + "c@{}}", "\\toprule",
                 " & \\multicolumn{%d}{c}{Source CPU (\\%% of a core) at kevents/s} & Per kevent/s \\\\" % len(levels),
                 "\\cmidrule(lr){2-%d}" % (len(levels) + 1),
                 "Source & " + " & ".join(f"{lev[q]:.0f}" for q in levels) + " & (\\% of a core) \\\\", "\\midrule"]
        for m in MODES[1:]:
            if m in mean.index:
                lines.append(LABEL[m] + " & " + " & ".join(f"{mean.loc[m, q]:.2f}" for q in levels)
                             + f" & {sl.loc[m, 'slope_per_kev']:.4f} \\\\")
        lines += ["\\bottomrule", "\\end{tabular}"]
        open(args.tex, "w").write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
