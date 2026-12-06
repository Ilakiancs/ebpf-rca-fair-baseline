#!/usr/bin/env python3
# Usage: drops.py <pilot dir>
import importlib.util, os, sys
import pandas as pd
P = sys.argv[1]
spec = importlib.util.spec_from_file_location("an", os.path.join(P, "analysis/analyze.py")); an = importlib.util.module_from_spec(spec); spec.loader.exec_module(an)
rows = []
for sub in ("results-net", "results-burst"):
    for name, label, wide in an.load_runs(os.path.join(P, sub)):
        t = wide.index.to_numpy(float); v = wide[(label["service"], "tcp_retrans_per_s")]
        rows.append({"cond": f'{label["fault"]} {label["level"]}', "base": v[t < label["inject_time"]].mean(),
                     "fault": v[(t >= label["inject_time"]) & (t <= label["end_time"])].mean()})
df = pd.DataFrame(rows).groupby("cond")[["base", "fault"]].median().round(2)
print("victim retransmits/s, median over runs (baseline vs fault window):"); print(df.to_string())
