#!/usr/bin/env python3
"""Usage: per_metric.py <pilot dir> <results subdir>
Exploratory: how well does each single metric alone rank the victim first? Removes the
multi-metric max-aggregation and unit effects of the arm comparison."""
import importlib.util, os, sys
import pandas as pd
P, sub = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("an", os.path.join(P, "analysis/analyze.py")); an = importlib.util.module_from_spec(spec); spec.loader.exec_module(an)
runs = an.load_runs(os.path.join(P, sub))
rows = []
for scorer in ("v2", "v3"):
    for name, label, wide in runs:
        s = an.robust_scores(wide, label["inject_time"], label["end_time"], scorer)
        for metric in s.index.get_level_values("metric").unique():
            per = s.xs(metric, level="metric").sort_values(ascending=False)
            if label["service"] not in per.index: continue
            r = list(per.index).index(label["service"]) + 1
            rows.append({"scorer": scorer, "cond": f'{label["fault"]} {label["level"]}', "metric": metric, "ac1": r == 1, "rr": 1 / r})
df = pd.DataFrame(rows)
keep = ["cpu_usage", "net_tx_bps", "psi_cpu_some", "tcp_retrans_per_s", "tcp_retrans_ratio", "ss_rtt_mean_ms", "ss_rtt_max_ms",
        "runq_wait_per_s", "ebpf_srtt_mean_us", "ebpf_srtt_max_us", "ebpf_rtx_per_s"]
pd.set_option("display.width", 200)
for k in ("ac1", "rr"):
    t = df[df.metric.isin(keep)].pivot_table(index="metric", columns=["scorer", "cond"], values=k, aggfunc="mean").reindex(keep).round(2)
    print(f"\n## single-metric {'AC@1' if k == 'ac1' else 'MRR'} (victim ranked by this metric alone)\n" + t.to_string())
