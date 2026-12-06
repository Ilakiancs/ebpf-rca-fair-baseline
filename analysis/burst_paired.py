#!/usr/bin/env python3
# Usage: paired.py <pilot dir>
import importlib.util, os, sys
import numpy as np, pandas as pd
from scipy.stats import wilcoxon
P = sys.argv[1]
spec = importlib.util.spec_from_file_location("an", os.path.join(P, "analysis/analyze.py")); an = importlib.util.module_from_spec(spec); spec.loader.exec_module(an)
rows = []
for name, label, wide in an.load_runs(os.path.join(P, "results-burst")):
    s = an.robust_scores(wide, label["inject_time"], label["end_time"], "v3")
    rr = {}
    for m in ("ebpf_srtt_max_us", "ebpf_srtt_mean_us", "ss_rtt_mean_ms", "ss_rtt_max_ms", "tcp_retrans_per_s"):
        per = s.xs(m, level="metric").sort_values(ascending=False)
        rr[m] = 1 / (list(per.index).index(label["service"]) + 1)
    for arm in ("E eBPF", "A0+K+S (no eBPF)"):
        rr[arm] = 1 / an.rank_of(s, an.ARMS[arm], label["service"])
    rows.append({"cond": f'{label["fault"]} {label["level"]}', **rr})
df = pd.DataFrame(rows)
def test(a, b):
    print(f"\n{a}  vs  {b}  (paired per-run reciprocal rank, Wilcoxon signed-rank, two-sided)")
    for c, g in df[df.cond.str.startswith("bdelay")].groupby("cond"):
        d = g[a] - g[b]
        p = wilcoxon(g[a], g[b]).pvalue if (d != 0).any() else 1.0
        print(f"  {c:16} n={len(g)}  mean diff {d.mean():+.2f}  wins/ties/losses {int((d>0).sum())}/{int((d==0).sum())}/{int((d<0).sum())}  p={p:.3f}")
test("ebpf_srtt_mean_us", "ss_rtt_mean_ms")   # pre-registered primary
test("ebpf_srtt_max_us", "ss_rtt_mean_ms")    # exploratory
test("E eBPF", "A0+K+S (no eBPF)")             # secondary, arm level
