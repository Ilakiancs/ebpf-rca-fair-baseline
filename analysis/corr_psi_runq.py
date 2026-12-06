#!/usr/bin/env python3
"""How closely PSI cpu.some tracks eBPF run-queue wait on the faulty service. Usage: corr_psi_runq.py <pilot dir>"""
import importlib.util, os, sys
import numpy as np, pandas as pd
P = sys.argv[1]
spec = importlib.util.spec_from_file_location("an", os.path.join(P, "analysis/analyze.py")); an = importlib.util.module_from_spec(spec); spec.loader.exec_module(an)
R = os.path.join(P, "results"); rows = []
for name in sorted(os.listdir(R)):
    if not name.startswith("20261206"): continue
    x = an.load_run(os.path.join(R, name))
    if x is None: continue
    label, wide = x
    if not label.get("valid", True): continue
    sv = wide[label["service"]]
    if {"psi_cpu_some", "runq_wait_per_s"} <= set(sv.columns):
        d = sv[["psi_cpu_some", "runq_wait_per_s"]].dropna()
        rows.append({"level": f'{label["fault"]} {label["level"]}', "r": d.corr(method="spearman").iloc[0, 1],
                     "ratio": (d.runq_wait_per_s.mean() / d.psi_cpu_some.mean()) if d.psi_cpu_some.mean() else np.nan})
df = pd.DataFrame(rows)
print("Spearman r between PSI cpu.some and eBPF runq_wait_per_s on the faulty service, per run:")
print(df.groupby("level").agg(runs=("r", "size"), median_r=("r", "median"), min_r=("r", "min"), runq_over_psi=("ratio", "median")).round(2).to_string())
