#!/usr/bin/env python3
"""Draws h1.svg from the 32 runs that decide H1. From the repository root: python3 analysis/action_figure.py results-aws-action OUT.svg"""
import math, sys
from statistics import mean
sys.path.insert(0, "analysis"); import action
rows = [r for r in action.table(action.load(sys.argv[1])[0]) if r["setting"] == action.MAIN]
INK, SOFT, GRID, BLUE = "#191919", "#666666", "#d9d9d9", "#257de0"
W, LEFT, PANEL, GAP, TOP, ROW = 860, 150, 325, 36, 72, 27
LO, HI, TICKS = math.log(.5), math.log(10), (.5, 1, 2, 4, 8)
names = sorted({r["victim"] for r in rows}); H = TOP + ROW * (len(names) + 1) + 74
o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Helvetica, Arial, sans-serif" font-size="13" fill="{INK}" role="img" aria-label="Freezing the burst pod gave lower latency than freezing the short-slice pod, for p99 and for the mean, in all eight services">',
     f'<rect width="{W}" height="{H}" fill="#ffffff"/>']
T = lambda x, y, s, more="": o.append(f'<text x="{x:.1f}" y="{y:.1f}" {more}>{s}</text>')
for i, v in enumerate(names + ["average"]):
    T(LEFT - 14, TOP + ROW * (i + .5) + 4 + (8 if v == "average" else 0), v.removesuffix("service"), 'text-anchor="end"' + (' font-weight="bold"' if v == "average" else ""))
for k, (goal, title, h1) in enumerate((("p99", "p99 latency", "H1 expected →"), ("mean", "Mean latency", "← H1 expected"))):
    x0 = LEFT + k * (PANEL + GAP); X = lambda z: x0 + (z - LO) / (HI - LO) * PANEL; end = TOP + ROW * (len(names) + 1) + 8; sign = 1 if goal == "p99" else -1
    T(x0, 24, title, 'font-weight="bold" font-size="15"')
    T(X(0) + (8 if k == 0 else -8), TOP - 14, h1, f'fill="{SOFT}" font-size="12" text-anchor="{"start" if k == 0 else "end"}"')
    for t in TICKS:
        o.append(f'<line x1="{X(math.log(t)):.1f}" x2="{X(math.log(t)):.1f}" y1="{TOP - 4}" y2="{end}" stroke="{INK if t == 1 else GRID}" stroke-width="{1.2 if t == 1 else 1}"/>')
        T(X(math.log(t)), end + 17, f"×{t:g}", f'text-anchor="middle" fill="{SOFT}" font-size="12"')
    for i, v in enumerate(names):
        y, z = TOP + ROW * (i + .5), [sign * mean(r[f"flips_freeze_{goal}"]) for r in rows if r["victim"] == v]
        o += [f'<circle cx="{X(q):.1f}" cy="{y:.1f}" r="4.5" fill="{BLUE}" fill-opacity=".75" stroke="#ffffff" stroke-width="1"/>' for q in z]
        o.append(f'<line x1="{X(mean(z)):.1f}" x2="{X(mean(z)):.1f}" y1="{y - 9:.1f}" y2="{y + 9:.1f}" stroke="{INK}" stroke-width="2"/>')
    y = TOP + ROW * (len(names) + .5) + 8; m = action.by_machine(rows, goal); a, b = sorted(sign * q for q in action.interval([list(m.values())], action.CONTRADICT)); c = sign * mean(m.values())
    o += [f'<line x1="{x0}" x2="{x0 + PANEL}" y1="{y - 15:.1f}" y2="{y - 15:.1f}" stroke="{GRID}"/>', f'<line x1="{X(a):.1f}" x2="{X(b):.1f}" y1="{y:.1f}" y2="{y:.1f}" stroke="{INK}" stroke-width="2"/>',
          f'<path d="M{X(c):.1f} {y - 6:.1f}l6 6l-6 6l-6 -6z" fill="{INK}" stroke="#ffffff"/>']
    T(X(b) + 10, y + 4, f"×{math.exp(c):.2f}", 'font-weight="bold"')
T(LEFT, H - 26, "Latency with the short-slice pod frozen ÷ latency with the burst pod frozen. Right of ×1: freezing the burst pod was better.", f'fill="{SOFT}" font-size="12"')
T(LEFT, H - 9, "Dots: the four runs of a service, one per machine. Bars: their average. Bottom row: 95% interval from the four machine averages.", f'fill="{SOFT}" font-size="12"')
o.append("</svg>"); open(sys.argv[2], "w").write("\n".join(o) + "\n")
