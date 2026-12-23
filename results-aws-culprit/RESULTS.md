# Naming the culprit of CPU contention with and without eBPF (pilot): results

Plan: `PREREG.md` in this folder (commit 372dc87, pushed to the public repository before the first run that
counts). Per-run answers: `runs.csv`. Reproduce with:

```
python3 analysis/culprit.py results-aws-culprit --tex paper/tables/culprit.tex
```

The paper calls the methods *usage* (N1), *correlation* (N2), *slices* (N3), *all waits* (E1) and *slow waits* (E2),
because N1-N3 are also the names of tests in Block N.

## Setup as run

One `c6i.2xlarge` in ap-south-1 (kernel 7.0.0-1021-aws, `environment.txt`), Online Boutique v0.10.7 with 30 users.
56 runs in the registered seeded order, 2026-12-22 19:04 to 23:02 UTC. All 56 are valid, and none had a failed health check.

## Correction, 2026-12-23: the latency figures are too high

**Affects release 1.6.0.** The latency probe did not spread its requests evenly. fortio starts its 8 connections together,
so at 100 requests/s the requests came in groups of 8 every 80 ms and partly queued behind each other. `PREREG.md`
gives the rate but does not mention the grouping, because we had not noticed it.

**Size of the effect.** After the pilot we measured both timings on the same kind of node, with D's loads (the innocent pod
re-tuned to 313 us off instead of 300) and nothing frozen. One run per victim, three 20 s phases per timing, no failed requests:

| Victim | p99, grouped ÷ spread | Mean, grouped ÷ spread |
| --- | --- | --- |
| cart | 1.17 | 2.12 |
| currency | 1.88 | 3.58 |
| productcatalog | 1.16 | 2.05 |
| recommendation | 2.58 | 3.70 |
| Geometric mean | **1.60** | **2.75** |

The runs are in `timing-check/`, which also covers four victims that the pilot did not use. Reproduce the table with:

```
python3 analysis/action.py --gates results-aws-culprit/timing-check
```

These 8 runs were made to prepare a follow-up study that is neither registered nor run, so `scripts/run_action.py` (the runner)
and `analysis/action.py` also contain code for that study. They do not count towards the pilot's 56 runs.

**What this changes**

- **Latencies in ms** describe grouped requests. With D's loads, spread requests saw lower values, by an amount that
  depends on the victim. We expect the same direction in A to C and E, but did not measure it.
- **Ratios between phases** used the same timing on both sides, but may still differ with spread requests. This covers the 71%
  in D, the "larger relief" counts in the trial runs and the gate 2 table in `PREREG.md`. We have not measured them again.
- **"Label confirmed"** compares p99 with the culprit frozen and p99 with the innocent pod frozen, so it could change too.
  Some runs were close: in C, p99 with the innocent pod frozen was 1.04 to 2.39 times the p99 with the culprit frozen
  (median 1.98).

**What this does not change**

- All five methods were scored on the same runs, so none had a different probe from the others.
- No method uses the measured latency. They read scheduler, `/proc` and cgroup data. The probe was part of the victim's
  load, though, so we cannot rule out that some answers would differ with spread requests.
- The counts below and the registered verdict for C stand as results **for grouped requests**. The pilot has not been
  repeated with spread ones.

No run, score or table was changed. Later experiments use fortio's `-uniform -jitter`.

## Verdict: eBPF not needed in C

The registered rule for C was N3 ≥ 13 and N3 no more than 2 below E2. Both were right in 16 of 16 runs, and freezing
confirmed the culprit in all 16.

| Scenario | Runs | N1 usage | N2 correlation | **N3 no eBPF** | E1 summed blame | **E2 eBPF** | Label confirmed |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A plain | 8 | 8 | 8 | **8** | 8 | **8** | 8 |
| B busy elsewhere | 8 | 0 | 1 | **8** | 8 | **8** | 8 |
| C low priority | 16 | 0 | 12 | **16** | 16 | **16** | 16 |
| D short slices (exploratory) | 16 | 0 | 3 | **16** | 4 | **16** | 15 |
| E no culprit | 8 | 8 | 8 | **8** | 8 | **8** | - |

- **Margins.** The culprit's N3 score was at least 20 times the next pod's in C, but only about 2 times in D.
- **E depends on the quota rule.** Without it, pods would have been wrongly accused in 8 of 8 runs by N1, N2 and E2, in 6
  by E1 and in none by N3.
- **Cost.** Blame probe 0.53% and `/proc` sampler 1.09% of one CPU on average.
- **D.** Freezing the innocent pod gave a median 71% of the relief of freezing the culprit, so D has no single clear
  culprit. In four trial runs with the CPU almost full (0.2 ms on, 0.1 ms off), N3 was wrong 4 times of 4 and E2 right
  4 of 4, with the label confirmed in 2.

## Trial runs (not part of the results)

`trial/` holds the 68 trial runs on the AWS node that `PREREG.md` describes, including the four behind the paper's
remark about an almost full CPU (`trial/one-cpu`, scenario D). Any folder can be analysed on its own, for example
`python3 analysis/culprit.py results-aws-culprit/trial/one-cpu`. The verdict line does not apply to them.

| Folder | Runs | What it tested |
| --- | --- | --- |
| `two-cpu` | 20 | All scenarios with the first design, two shared CPUs |
| `gate2-one-cpu`, `gate2-two-cpu` | 4 + 4 | Gate 2: is the contention real? |
| `one-cpu` | 16 | B to E with one shared CPU; D with 0.2 ms on, 0.1 ms off |
| `round1-off200`, `-off300`, `-off400` | 12 | D calibration, round 1 (innocent pod: 200 us on, then this many us off) |
| `round2-off50`, `-off100`, `-off200` | 12 | D calibration, round 2 (50 us on, culprit half as often) |

**The intended culprit was not always the best pod to act on** (exploratory, one short run per victim and setup). In
round 2, N3 and E2 both named the intended culprit in 12 of 12 runs, but freezing it gave the larger relief in only 3.

## Consequence for the paper

Versions up to 1.5.0 said that naming the culprit "requires scheduler attribution". As decided in the plan, that claim
was corrected: the pilot shows that eBPF is not always required, not that it never is.

## Deviations

- None in the runs or the scoring.
- After the runs, `analysis/culprit.py` gained the `--tex` option, which writes the paper's table. The scores are unchanged.

## Limits

Synthetic culprits, one node type, one kernel, the victim given, at most 16 runs per scenario, and grouped latency requests
(see the correction above). The design was changed after trial runs; `PREREG.md` lists every change.
