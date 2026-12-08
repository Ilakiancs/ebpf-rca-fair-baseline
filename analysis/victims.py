#!/usr/bin/env python3
"""Are the headline comparisons driven by one victim service?

Each experiment injected faults into four victim services, so runs are not independent: runs on
the same victim share its call graph, traffic and noise. For each headline contrast (a paired
difference in the victim's reciprocal rank, metric or arm a minus b), this reports:

  pooled     the run-level Wilcoxon test used in the paper
  victims    mean difference per victim, and how many of the four favour a
  LOVO       the largest Wilcoxon p-value when any one victim is left out
  mixed      linear mixed model, difference ~ 1 + (1 | victim): estimate, 95% CI, p
  cluster    95% two-stage bootstrap CI (resample victims, then runs within each victim)

With four victims the mixed model's variance component and the cluster bootstrap are coarse;
they are reported to show the direction and rough size of the victim effect, not as tests with
nominal error rates.

Needs numpy, pandas, scipy and statsmodels.
Usage: python3 victims.py [pilot dir]   (writes victims.csv there and prints a table)
"""
import os
import sys
import warnings

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze as an  # noqa: E402

warnings.filterwarnings("ignore")

NOEBPF = "A0+K+S (no eBPF)"
NOEBPF_FAST = "A0+K+S+S1 (no eBPF, fast polling)"
# (experiment, condition prefix, a, b, one-sided?) ; a and b are metrics or arms
CONTRASTS = [
    ("results", "neighbor", "psi_cpu_some", "runq_wait_per_s", False),
    ("results", "neighbor", "K kernel counters", "E eBPF", False),
    ("results", "neighbor", NOEBPF, "A0+K+S+E (all)", False),
    ("results-net", "delay", "S socket polling", "E eBPF", False),
    ("results-net", "delay", NOEBPF, "A0+K+S+E (all)", False),
    ("results-net", "loss", "K kernel counters", "E eBPF", False),
    ("results-net", "loss", "tcp_retrans_per_s", "ebpf_rtx_per_s", False),
    ("results-burst", "bdelay", "E eBPF", NOEBPF, False),
    ("results-confirm", "bdelay", "ebpf_srtt_max_us", "ss_rtt_mean_ms", True),    # H1
    ("results-confirm", "bdelay", "ebpf_srtt_max_us", "ss1_rtt_max_ms", True),    # H2
    ("results-confirm", "bdelay", "E eBPF", NOEBPF_FAST, True),                   # H3
]


def per_run_rr(root, keys):
    rows = []
    for name, label, wide in an.load_runs(root):
        s = an.robust_scores(wide, label["inject_time"], label["end_time"], "v3")
        row = {"run": name, "cond": f'{label["fault"]} {label["level"]}', "victim": label["service"]}
        for k in keys:
            if k in an.ARMS:
                r = an.rank_of(s, an.ARMS[k], label["service"])
                row[k] = 1 / r if r else np.nan
            elif k in s.index.get_level_values("metric"):
                per = s.xs(k, level="metric").sort_values(ascending=False)
                row[k] = 1 / (list(per.index).index(label["service"]) + 1) if label["service"] in per.index else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


def wil(d, alt):
    d = d.dropna()
    return wilcoxon(d, alternative=alt).pvalue if (d != 0).sum() >= 2 else np.nan


def mixed(df):
    import statsmodels.formula.api as smf
    if df["d"].abs().sum() == 0:
        return 0.0, 0.0, 0.0, np.nan
    try:
        # Powell, not L-BFGS: when the victim variance is estimated at zero, L-BFGS in statsmodels
        # returned intercepts that differ from the paired mean (e.g. 0.00 for a mean of -0.06).
        fit = smf.mixedlm("d ~ 1", df, groups=df["victim"]).fit(reml=True, method="powell")
        lo, hi = fit.conf_int().loc["Intercept"]
        return fit.params["Intercept"], lo, hi, fit.pvalues["Intercept"]
    except Exception:
        return np.nan, np.nan, np.nan, np.nan


def cluster_boot(df, n=5000, seed=1):
    rng = np.random.default_rng(seed)
    groups = [g["d"].to_numpy() for _, g in df.groupby("victim")]
    est = np.empty(n)
    for i in range(n):
        pick = rng.integers(len(groups), size=len(groups))
        est[i] = np.mean(np.concatenate([rng.choice(groups[j], size=len(groups[j])) for j in pick]))
    return np.percentile(est, [2.5, 97.5])


def main():
    pilot = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..")
    cache, out = {}, []
    for root, cond, a, b, one_sided in CONTRASTS:
        keys = tuple(sorted({k for r, _, x, y, _ in CONTRASTS if r == root for k in (x, y)}))
        if root not in cache:
            cache[root] = per_run_rr(os.path.join(pilot, root), keys)
        df = cache[root]
        df = df[df["cond"].str.startswith(cond)].copy()
        df["d"] = df[a] - df[b]
        df = df.dropna(subset=["d"])
        alt = "greater" if one_sided else "two-sided"
        per_v = df.groupby("victim")["d"].mean()
        lovo = [wil(df[df["victim"] != v]["d"], alt) for v in per_v.index]
        est, lo, hi, p_mix = mixed(df)
        if one_sided and not np.isnan(p_mix):  # one-sided p from the two-sided Wald test
            p_mix = p_mix / 2 if est > 0 else 1 - p_mix / 2
        blo, bhi = cluster_boot(df)
        out.append({
            "experiment": root, "faults": cond, "a": a, "b": b, "alternative": alt, "n": len(df),
            "mean_diff": round(df["d"].mean(), 3), "p_pooled": wil(df["d"], alt),
            "victims_a_better": int((per_v > 0).sum()), "victims_tied": int((per_v == 0).sum()),
            "victims_b_better": int((per_v < 0).sum()),
            "per_victim": "; ".join(f"{v}:{x:+.2f}" for v, x in per_v.items()),
            "p_lovo_max": np.nanmax(lovo) if not all(np.isnan(lovo)) else np.nan,
            "mixed_est": round(est, 3), "mixed_lo": round(lo, 3), "mixed_hi": round(hi, 3), "p_mixed": p_mix,
            "boot_lo": round(blo, 3), "boot_hi": round(bhi, 3),
        })
    res = pd.DataFrame(out)
    res.to_csv(os.path.join(pilot, "victims.csv"), index=False)
    with pd.option_context("display.width", 250, "display.max_colwidth", 80):
        print(res.drop(columns=["per_victim"]).to_string(index=False, float_format=lambda x: f"{x:.3g}"))
        print()
        print(res[["experiment", "faults", "a", "b", "per_victim"]].to_string(index=False))


if __name__ == "__main__":
    main()
