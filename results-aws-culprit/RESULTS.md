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

Synthetic culprits, one node type, one kernel, the victim given, and 16 runs per scenario. The design was changed after trial
runs; `PREREG.md` lists every change.
