#!/usr/bin/env python3
"""Regenerates every figure and table in the paper from the run data.

Usage: python3 make_figs.py            (run from pilot/paper; writes figs/*.pdf and tables/*.tex)
Scorer v3 (median robust z with a noise floor) throughout, as pre-registered from pilot 2 on.
"""
import importlib.util
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

HERE = os.path.dirname(os.path.abspath(__file__))
PILOT = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location("an", os.path.join(PILOT, "analysis/analyze.py"))
an = importlib.util.module_from_spec(spec)
spec.loader.exec_module(an)
os.makedirs(os.path.join(HERE, "figs"), exist_ok=True)
os.makedirs(os.path.join(HERE, "tables"), exist_ok=True)

# Validated reference palette, light mode, first three categorical slots (all-pairs safe).
# Every series also gets its own marker or hatch and a direct label, so print in grayscale works.
C = {"blue": "#257de0", "orange": "#f47230", "aqua": "#00b894"}
TEXT, GRID = "#191919", "#d9d9d9"
plt.rcParams.update({
    "font.family": "serif", "font.size": 7.5, "axes.labelsize": 7.5, "axes.titlesize": 7.5,
    "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 6.8, "axes.edgecolor": "#999999",
    "axes.linewidth": 0.6, "xtick.color": TEXT, "ytick.color": TEXT, "axes.labelcolor": TEXT,
    "pdf.fonttype": 42,
})
COL_W = 3.33  # ACM sigconf column width, inches


def runs(sub):
    return an.load_runs(os.path.join(PILOT, sub))


def per_run_rr(sub, metrics=(), arms=()):
    """One row per valid run: condition, and reciprocal rank of the victim per metric / arm."""
    rows = []
    for name, label, wide in runs(sub):
        s = an.robust_scores(wide, label["inject_time"], label["end_time"], "v3")
        row = {"cond": f'{label["fault"]} {label["level"]}', "service": label["service"]}
        for m in metrics:
            if m in s.index.get_level_values("metric"):
                per = s.xs(m, level="metric").sort_values(ascending=False)
                row[m] = 1 / (list(per.index).index(label["service"]) + 1) if label["service"] in per.index else np.nan
        for a in arms:
            r = an.rank_of(s, an.ARMS[a], label["service"])
            row[a] = 1 / r if r else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


def wilson(k, n, z=1.96):
    """95% Wilson score interval for k successes in n runs: (lower, upper)."""
    if n == 0:
        return (np.nan, np.nan)
    ph = k / n
    c = (ph + z * z / (2 * n)) / (1 + z * z / n)
    h = z * np.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return c - h, c + h


def ac1_ci(series):
    """AC@1 of a column of reciprocal ranks, with its Wilson interval as error-bar half-widths."""
    hits = series.dropna() == 1
    k, n = int(hits.sum()), int(hits.size)
    lo, hi = wilson(k, n)
    v = k / n
    return v, v - lo, hi - v


def style(ax):
    ax.grid(axis="y", color=GRID, linewidth=0.5)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def save(fig, name):
    fig.savefig(os.path.join(HERE, "figs", name), bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)


def write(name, text):
    with open(os.path.join(HERE, "tables", name), "w") as f:
        f.write(text)


# ---------------------------------------------------------------- Pilot 1: CPU contention
cpu_arms = {"A0 app": ("App metrics (cAdvisor-style)", C["orange"], "s"),
            "K kernel counters": ("PSI + cpu.stat", C["blue"], "o"),
            "E eBPF": ("eBPF run-queue latency", C["aqua"], "^")}
cpu = per_run_rr("results", arms=list(cpu_arms))
nb = cpu[cpu.cond.str.startswith("neighbor")].copy()
levels = ["neighbor 1x25", "neighbor 1x50", "neighbor 1x100", "neighbor 3x100"]
ticks = ["1 × 25%", "1 × 50%", "1 × 100%", "3 × 100%"]
fig, ax = plt.subplots(figsize=(COL_W, 1.65))
for j, (arm, (lab, col, mk)) in enumerate(cpu_arms.items()):
    st = [ac1_ci(nb[nb.cond == l][arm]) for l in levels]
    x = np.arange(4) + (j - 1) * 0.07  # small offset so overlapping intervals stay readable
    ax.errorbar(x, [a for a, _, _ in st], yerr=[[l for _, l, _ in st], [h for _, _, h in st]], color=col,
                marker=mk, markersize=4.5, linewidth=1.4, elinewidth=0.8, capsize=2, label=lab)
ax.set_xticks(range(4), ticks)
ax.set_xlabel("Noisy neighbour on the victim's CPU (workers × load)")
ax.set_ylabel("AC@1 (12 runs / point)")
ax.set_ylim(-0.03, 1.05)
ax.legend(loc="center", bbox_to_anchor=(0.5, 0.56), frameon=False, handlelength=1.6)
style(ax)
save(fig, "cpu_ac1.pdf")

# PSI vs eBPF run-queue wait, per run on the victim
corr = []
for name, label, wide in runs("results"):
    v = wide[label["service"]][["psi_cpu_some", "runq_wait_per_s"]].dropna()
    corr.append(v.corr(method="spearman").iloc[0, 1])
cpu_r = np.median(corr)

# ---------------------------------------------------------------- Pilot 2: steady network faults
net_metrics = [("tcp_retrans_per_s", r"TCP retransmits/s (\texttt{/proc/net/snmp})", "free"),
               ("ebpf_rtx_per_s", r"TCP retransmits/s (eBPF tracepoint)", "eBPF"),
               ("ss_rtt_mean_ms", r"Mean socket RTT (\texttt{ss} poll, 5\,s)", "free"),
               ("ebpf_srtt_mean_us", r"Mean srtt per segment (eBPF)", "eBPF"),
               ("ebpf_srtt_max_us", r"Max srtt per window (eBPF)", "eBPF"),
               ("psi_cpu_some", r"PSI \texttt{cpu.some}", "free"),
               ("cpu_usage", r"CPU usage (cAdvisor-style)", "app")]
net = per_run_rr("results-net", metrics=[m for m, _, _ in net_metrics])
conds = ["delay 5", "delay 50", "loss 1", "loss 5"]
lines = [r"\begin{tabular}{@{}lllll@{}}", r"\toprule",
         r"Signal (source) & \multicolumn{2}{c}{Delay} & \multicolumn{2}{c}{Loss} \\",
         r"\cmidrule(lr){2-3}\cmidrule(lr){4-5}",
         r" & 5\,ms & 50\,ms & 1\,\% & 5\,\% \\", r"\midrule"]
for m, lab, _ in net_metrics:
    cells = []
    col = {c: net[net.cond == c][m] for c in conds}
    best = {c: max(net[net.cond == c][mm].mean() for mm, _, _ in net_metrics) for c in conds}
    for c in conds:
        v = col[c].mean()
        cell = f"{v:.2f}"
        cells.append(r"\textbf{" + cell + "}" if abs(v - best[c]) < 1e-9 else cell)
    lines.append(f"{lab} & " + " & ".join(cells) + r" \\")
lines += [r"\bottomrule", r"\end{tabular}"]
write("net_mrr.tex", "\n".join(lines) + "\n")

# ---------------------------------------------------------------- Dilution
dil_conds = [("results-net", "loss 1", "Loss 1\\%"), ("results-net", "loss 5", "Loss 5%"),
             ("results-burst", "bloss 10x1", "Bursty loss")]
series = [("tcp_retrans_per_s", "Retransmits alone", C["blue"], ""),
          ("K kernel counters", "Counter arm (K)", C["orange"], "////"),
          ("E eBPF", "eBPF arm (E)", C["aqua"], "....")]
dil_df = {sub: per_run_rr(sub, metrics=["tcp_retrans_per_s"], arms=["K kernel counters", "E eBPF"])
          for sub in {s for s, _, _ in dil_conds}}
fig, ax = plt.subplots(figsize=(COL_W, 1.55))
width = 0.26
for i, (key, lab, col, hatch) in enumerate(series):
    st = [ac1_ci(dil_df[sub][dil_df[sub].cond == cond][key]) for sub, cond, _ in dil_conds]
    vals = [a for a, _, _ in st]
    x = np.arange(len(dil_conds)) + (i - 1) * (width + 0.02)
    ax.bar(x, vals, width, color=col, edgecolor="white", linewidth=0.6, hatch=hatch, label=lab)
    ax.errorbar(x, vals, yerr=[[l for _, l, _ in st], [h for _, _, h in st]], fmt="none", ecolor="#555555",
                elinewidth=0.7, capsize=1.8)
    for xi, (v, _, h) in zip(x, st):
        ax.text(xi, v + h + 0.02, f"{v:.2f}", ha="center", va="bottom", fontsize=5.6, color=TEXT)
ax.set_xticks(range(len(dil_conds)), [l.replace("\\%", "%") for _, _, l in dil_conds])
ax.set_ylabel("AC@1 (12 runs / bar)")
ax.set_ylim(0, 1.22)
ax.legend(loc="upper center", ncol=3, frameon=False, bbox_to_anchor=(0.5, 1.2), handlelength=1.4)
style(ax)
save(fig, "dilution.pdf")

# Scorer sensitivity table: AC@1 of K and E arms under each scorer
sens_rows = []
for sub, cond_prefix, lab in [("results", "neighbor", "CPU neighbour (48 runs)"),
                              ("results-net", "loss 5", "Loss 5\\% (12 runs)"),
                              ("results-net", "delay 50", "Delay 50\\,ms (12 runs)")]:
    acc = {}
    for sc in an.SCORERS:
        res, _ = an.evaluate(runs(sub), sc)
        sel = res[res.fault.str.cat(res.level, sep=" ").str.startswith(cond_prefix)]
        for arm in ("K kernel counters", "E eBPF"):
            acc[(sc, arm)] = sel[sel.arm == arm]["ac1"].mean()
    sens_rows.append((lab, acc))
lines = [r"\begin{tabular}{@{}lcccccccc@{}}", r"\toprule",
         r" & \multicolumn{2}{c}{v0 max} & \multicolumn{2}{c}{v1 max+floor} & \multicolumn{2}{c}{v2 median} & \multicolumn{2}{c}{v3 median+floor} \\",
         r"\cmidrule(lr){2-3}\cmidrule(lr){4-5}\cmidrule(lr){6-7}\cmidrule(lr){8-9}",
         r"Faults & K & E & K & E & K & E & K & E \\", r"\midrule"]
for lab, acc in sens_rows:
    lines.append(lab + " & " + " & ".join(f"{acc[(sc, a)]:.2f}" for sc in an.SCORERS for a in ("K kernel counters", "E eBPF")) + r" \\")
lines += [r"\bottomrule", r"\end{tabular}"]
write("sensitivity.tex", "\n".join(lines) + "\n")

# ---------------------------------------------------------------- Pilot 3 + confirmation: bursts
def paired(df, a, b, alternative="two-sided"):
    d = (df[a] - df[b]).dropna()
    p = wilcoxon(d, alternative=alternative).pvalue if (d != 0).sum() >= 2 else float("nan")
    return d.mean(), int((d > 0).sum()), int((d == 0).sum()), int((d < 0).sum()), p


def rank_biserial(df, a, b):
    """Matched-pairs rank-biserial correlation (Kerby 2014), ties dropped: effect size for Wilcoxon."""
    d = (df[a] - df[b]).dropna()
    d = d[d != 0]
    if d.empty:
        return float("nan")
    r = d.abs().rank()
    return (r[d > 0].sum() - r[d < 0].sum()) / r.sum()


burst_metrics = ["ebpf_srtt_max_us", "ebpf_srtt_mean_us", "ss_rtt_mean_ms", "ss_rtt_max_ms", "ss1_rtt_mean_ms", "ss1_rtt_max_ms"]
burst_arms = ["E eBPF", "A0+K+S (no eBPF)", "A0+K+S+S1 (no eBPF, fast polling)"]
b3 = per_run_rr("results-burst", metrics=burst_metrics, arms=burst_arms)
bc = per_run_rr("results-confirm", metrics=burst_metrics, arms=burst_arms)
have_confirm = len(bc) >= 32  # only once the run is complete (the runner repeats invalid runs)

rows = []  # (experiment, condition label, df subset)
for cond, lab in [("bdelay 20x1", "20\\,ms $\\times$ 1\\,s"), ("bdelay 100x1", "100\\,ms $\\times$ 1\\,s"),
                  ("bdelay 100x0.5", "100\\,ms $\\times$ 0.5\\,s")]:
    rows.append(("Pilot", lab, b3[b3.cond == cond]))
if have_confirm:
    for cond, lab in [("bdelay 100x0.5", "100\\,ms $\\times$ 0.5\\,s"), ("bdelay 100x0.25", "100\\,ms $\\times$ 0.25\\,s")]:
        rows.append(("Confirm.", lab, bc[bc.cond == cond]))
lines = [r"\begin{tabular}{@{}llccccc@{}}", r"\toprule",
         r" & Burst & $n$ & eBPF srtt max & \texttt{ss} 5\,s mean & \texttt{ss} 1\,s max & E vs.\ best no-eBPF arm \\", r"\midrule"]
for exp, lab, df in rows:
    ss1 = f"{df['ss1_rtt_max_ms'].mean():.2f}" if "ss1_rtt_max_ms" in df and df["ss1_rtt_max_ms"].notna().any() else "--"
    base_arm = "A0+K+S+S1 (no eBPF, fast polling)" if exp == "Confirm." else "A0+K+S (no eBPF)"
    md, w, t, l, p = paired(df, "E eBPF", base_arm)
    lines.append(f"{exp} & {lab} & {len(df)} & {df['ebpf_srtt_max_us'].mean():.2f} & {df['ss_rtt_mean_ms'].mean():.2f} & {ss1} & "
                 f"${md:+.2f}$ ({w}/{t}/{l}, $p={p:.3f}$) \\\\")
lines += [r"\bottomrule", r"\end{tabular}"]
write("burst.tex", "\n".join(lines) + "\n")

# Pre-registered confirmation tests (one-sided, pooled over both levels)
if have_confirm:
    out = []
    for name, a, b in [("H1", "ebpf_srtt_max_us", "ss_rtt_mean_ms"), ("H2", "ebpf_srtt_max_us", "ss1_rtt_max_ms"),
                       ("H3", "E eBPF", "A0+K+S+S1 (no eBPF, fast polling)")]:
        md, w, t, l, p = paired(bc, a, b, "greater")
        out.append(f"{name}: {a} > {b}: n={len(bc)} mean diff {md:+.3f} wins/ties/losses {w}/{t}/{l} "
                   f"one-sided p={p:.2e} rank-biserial r={rank_biserial(bc, a, b):+.2f}")
    with open(os.path.join(PILOT, "results-confirm", "prereg_tests.txt"), "w") as f:
        f.write("\n".join(out) + "\n")
    print("\n".join(out))

    # Figure: MRR by burst length for the confirmation run
    fig, ax = plt.subplots(figsize=(COL_W, 1.6))
    cl = [("bdelay 100x0.25", "0.25 s"), ("bdelay 100x0.5", "0.5 s")]
    ser = [("ebpf_srtt_max_us", "eBPF srtt max", C["aqua"], "^"), ("ss1_rtt_max_ms", "ss every 1 s (max)", C["blue"], "o"),
           ("ss_rtt_mean_ms", "ss every 5 s (mean)", C["orange"], "s")]
    for m, lab, col, mk in ser:
        ax.plot(range(len(cl)), [bc[bc.cond == c][m].mean() for c, _ in cl], color=col, marker=mk, markersize=4.5,
                linewidth=1.4, label=lab)
    ax.set_xticks(range(len(cl)), [l for _, l in cl])
    ax.set_xlim(-0.3, len(cl) - 0.7)
    ax.set_xlabel("100 ms delay burst length (every 7 s)")
    ax.set_ylabel("MRR (16 runs / point)")
    ax.set_ylim(0, 1.05)
    ax.legend(loc="lower right", frameon=False, handlelength=1.6)
    style(ax)
    save(fig, "burst_confirm.pdf")

with open(os.path.join(HERE, "tables", "numbers.tex"), "w") as f:
    f.write(f"\\newcommand{{\\cpuR}}{{{cpu_r:.2f}}}\n")
    f.write(f"\\newcommand{{\\nCpu}}{{{len(cpu)}}}\\newcommand{{\\nNet}}{{{len(net)}}}\\newcommand{{\\nBurst}}{{{len(b3)}}}"
            f"\\newcommand{{\\nConfirm}}{{{len(bc)}}}\n")
print(f"done: cpu runs {len(cpu)}, net {len(net)}, burst {len(b3)}, confirm {len(bc)}; median Spearman r {cpu_r:.2f}")
