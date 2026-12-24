# Audit of the action study, before any study run

Done 2026-12-23 by the AI assistant that also designed the study, so it is not an independent review. The study was **already registered** when
this audit was asked for (commit `a24b491`, 2026-12-23). No study run exists, so changes are still possible, but only as a dated amendment that says why.
The author accepted the proposals the same day, with additions. **What counts is [AMENDMENT-1.md](AMENDMENT-1.md)**; this file records how it came about. Later reviews changed H3 ([REVIEW.md](REVIEW.md)) and the tests of H1 and H2 ([COMMON-MEAN.md](COMMON-MEAN.md)). Numbers marked (sim) come from `python3 results-aws-action/audit.py`.

## Verdict

**Do not start as registered. H1 is sound. H2 and H3 need changes first.**

| # | Finding | Severity | Fix |
| --- | --- | --- | --- |
| 1 | The registered chance of confirming H2 (0.87) is wrong. With the pilot runs weighted like the registered settings it is **about 3% at best** (sim) | High | Correct the figure. Keep H2, expect it to fail |
| 2 | H3 is only tested if H2 holds, so the eBPF question would almost never be answered | High | Test H2 and H3 side by side after H1 |
| 3 | H3 averages p99 and mean, so a loss on one can hide behind the other | High | Test each goal on its own; both must pass |
| 4 | `ttest()` reports p = 0 when both methods always name the same pod | High | Report no p-value; use an agreement rule |
| 5 | Services speed up while they warm up (payment, ad) | Medium | Warm-up before the study and before each run; mirrored order |
| 6 | No confidence intervals, no "inconclusive" outcome, no limit on repeating invalid runs | Medium | Added in the amendment |
| 7 | One machine carries the whole study | Medium | Split the runs over two fresh deployments, same cost |
| 8 | CoTail's tables already show a tail measure and mean latency favouring different actions | Medium | Narrow the wording, cite it |

## 1. H3 and the t-test

**Averaging hides losses.** With an averaged margin of 5 points, one goal may lose almost 10 if the other loses nothing. Checked with a pair known to be wrong on
the mean, `slices` for both goals, whose loss on the mean is 8.1 points in scenario A and 3.0 in B:

| Pair tested against the eBPF pair (sim) | Averaged H3 passes, A / B | Per-goal H3 passes, A / B |
| --- | --- | --- |
| The planned pair (`slices` for p99, `share` for mean) | 100% / 100% | 100% / 56% |
| `slices` for both | **34% / 86%** | 0% / 48% |
| Always the worse pod | 0% / 0% | 0% / 0% |

A and B differ in the four settings with 1 ms slices, which the pilot never ran. A: they behave like the 0.2 ms ones. B: `slices` names the short-slice pod there.

**The 5-point margin.** It remains a judgement. Three facts support it, all from existing data:

- It is about the error of one reading. With spread requests, p99 varies by about 6% between identical 20 s readings (payment left out), which is
  roughly 4 points of latency removed. An operator could not see a smaller loss in one look.
- It keeps most of the benefit. In the pilot's D setting the better pod removed 58% (p99) and 45% (mean), so 5 points is 9-11% of the gain.
- It is smaller than the cost of naming the wrong pod in D: 18 points at p99, 8.5 on the mean.

**Weak spot:** on the mean the two pods can be close (3.5 points apart in one pilot load). There, 5 points forgives even a wrong answer. So H3 for a goal should count only if
*always* naming the worse pod would fail the same test. Results at 2 and 10 points are reported next to it; they cannot change the decision.

**Zero variance.** If both methods name the same pod in all 72 runs, every difference is exactly 0 and the code returns p = 0. This is likely: in the pilot `slices` and E2 agreed in
40 of 44 D-type runs. How often the test passes when the true loss is exactly 5 points, where 5% is allowed (sim):

| Disagreements | Loss each | t-test passes | Zero variance |
| --- | --- | --- | --- |
| Spread evenly over runs | 10 / 30 / 80 points | 6% / 8% / 10% | 0% / 0% / 1% |
| All in a few services | 20 / 30 / 50 / 80 points | **10% / 23% / 43% / 60%** | 10% / 23% / 43% / 60% |

- Within the services tested, the error is small. Seventy-two agreements bound the disagreement rate below 4.1%.
- For *other* services, no test on eight can rescue the claim. So H3 has to be worded for these eight services and settings only.
- **Agreement rule** (*replaced in the amendment, because it also punished harmless disagreement*): H3 for a goal also needs (upper 95% bound of the disagreement rate) × (largest gap between the two pods) below 5 points. For evenly spread
  disagreements this cuts the error to 2% or less, at little cost when the true loss is near 1 point (97% against 100%).
- H1 is not affected: its values are measured latencies and never have zero variance.

## 2. Power

**H1**, 8 victims, 2 runs each, with the noise measured in the gate runs. The pilot's variation between services is kept at full size:

| True effect, compared with the pilot | Registered estimate | Revised (sim) |
| --- | --- | --- |
| 100% | 1.00 | 0.99 |
| 75% | 0.94 | 0.86 |
| 50% | 0.61 | **0.45** |
| 25% | not given | 0.08 |
| No effect | not given | 0.003 |
| Only one half is real | not given | 0.05, as intended |

The effect with spread requests is unknown. It cannot be estimated from the gate runs, because they deliberately measured no latency while one pod was acted on. That separation should stay.

**H2 will probably fail.** `slices` names the burst pod whenever the other pod's slices are 0.2 ms. That was right at p99 when bursts were frequent (+17 to +26 points), but **wrong when they were rare
(-8 to -12)**. Half the registered settings have rare bursts, so the two cancel out. The registered 0.87 came from pooling pilot runs in which frequent bursts were
over-represented. The pilot table in `PREREG.md` already showed this; the power estimate ignored it.

**What would add power?** At half the pilot's effect (sim):

| Design | Chance of confirming H1 |
| --- | --- |
| 8 victims, 2 runs each (registered) | 0.45 |
| 8 victims, 4 or 8 runs each | 0.50 / 0.52 |
| 12 victims, 2 runs each | 0.71 |
| 16 victims, 2 runs each | 0.87 |

More repetitions barely help. More *services* do, but this application has no more like these eight. That is an argument for the second application already planned if H1 holds, not for
a longer run now.

## 3. Validity

- **Payment's drift is not contention.** It was not a drift of the healthy baseline either: the 6.0 to 3.4 ms are readings with both pods busy. The mean also fell 17% with **both pods frozen**, and payment's own CPU use fell from
  0.035 to 0.024 cores at the same request rate. That fits a service warming up. *Added the same day:* in the slow first block payment was also being stopped by its own CPU limit (1.6 ms per s, then 0), which this audit had missed at first.
- **ad has the same problem, in a sharper form.** Its p99 was 38.8 ms in the baseline and 11.3 ms in the first frozen phase, then 0.3 ms. In exactly those two windows its own CPU limit stopped it, for 11.8 and 5.5 ms per s. One such spike under a single action would distort that run.
- **The other six are stable:** p99 changed by -5% to +15% between the first and last block.
- **Order.** The registered order is balanced overall (burst first in 25 of 48 blocks), but not per victim. If all eight drifted like payment, single victims would be off by up to 0.09 in the log ratio and
  the average by 0.001. The pilot's effect is 0.36. Reversing run 1's order for run 2 cancels steady drift completely, at no cost. It does not cancel ad's spike; warm-up has to.
- **Carryover.** "Do nothing" readings right after both pods were frozen were 1.6% above the run's average (5 readings), the others 0.4% below (19). No sign of carryover, but too few to rule it out.
- **Halving may give another answer.** `cpu.max` limits CPU per 100 ms, so halving gives *fewer* bursts, not shorter ones, and the tail may barely improve. The study should therefore say "freezing" unless halving agrees.
- **Gate data stay separate.** This audit used only phases with nothing or both pods acted on. No latency exists for acting on one pod.

## 4. Novelty

CoTail, CPI², R2Act and SchedBlame were read in full before the registration. Six more papers were fetched for this audit, and only their evaluation passages were searched. The searches found no paper that makes our main point.

| Work | Acts and measures? | Chooses between neighbours? | Depends on the goal? | Accepts several answers? |
| --- | --- | --- | --- | --- |
| CPI² (EuroSys 2013) | Yes | Top suspect only | No, one averaged number | Any that helps |
| PANDA (2511.08803) | No, expert labels | Yes | No | No |
| SchedBlame (2609.02052) | Planned | Yes | No | No |
| CoTail (2609.05425) | Yes, with regret | No, how to protect the victim | **Yes, across metrics** | Regret |
| R2Act (2607.04623) | Partly, by replay | No, which operation | No | Yes, a set |
| MicroRemed (2511.01166) | Yes | No | No | Any that restores the system |
| ORCA-bench (2607.28545) | No | No | No | Yes, a set |
| Murphy (SIGCOMM 2023) | No | Yes, which client | No | Yes, a relaxed score |
| Sage (2112.06263) | Predicted, not acted | No | No, tail only | No |
| Agar (2610.36636) | Predicted, not acted | No | p95 target only | Not applicable |
| CloudIR-Bench (2610.29185) | No, text similarity | No | No | No |
| **This study** | **Yes, each pod in turn** | **Yes** | **Yes, p99 against mean** | **Tests whether that is enough** |

**Evidence against us:**

- **CoTail goes further than our notes said.** For its ffmpeg workload, real-time priority suppresses P95/P99 stage tails best (15% against -10% for NUMA isolation), while NUMA isolation gives the best mean latency. The held-out image workload also splits. These are internal stage
  tails and ways to protect the victim, but "the best action can differ between tail and mean" cannot be our claim. **Which neighbour** still can.
- **Queueing theory** has long known that the best scheduling rule for the mean is often not the best for the tail.
- **Accepting several answers** in scoring is already done (R2Act, ORCA-bench, Murphy).

**What is left:** with two neighbours contending at once, which one to act on flips with the latency goal, and a check that only asks "did it help?" accepts both. If H1 fails, nothing new is left, and the null result is the finding.

## 5. Reproducibility

| Check | Result |
| --- | --- |
| Zenodo ZIP of 1.6.1 | **Verified.** Downloaded, checksum matches, all 5,684 files identical to the tag `v1.6.1`, correction included |
| `NOVELTY.md` reference | Already gone from the registration. The only mention left is the line in `.gitignore` that keeps it private |
| Correction recorded | Yes, in `PREREG.md` under "Gates" |
| Hypotheses, exclusion rules, tests, thresholds | In `PREREG.md` |
| Estimands, intervals, inconclusive outcome, limit on repeats | **Missing**, added in the amendment |

## Recommendations

Worked out in [AMENDMENT-1.md](AMENDMENT-1.md).

**If all three fail** the study still says something: how large the flip is at most in these services, and that a rule from the pilot did not carry over.

## Time and cost

| | Registered | Amended |
| --- | --- | --- |
| Runs | 72 | 72 |
| Machine time | about 9 h plus set-up | about 10 h of runs plus 1.5 h of set-up and warm-up |
| Cost at $0.34/h | $3-4 | **about $4-5** |

The AWS account allows 8 vCPUs at once, which is one `c6i.2xlarge`, so the two deployments run one after the other. A higher limit would halve the wait, not the cost.

## Limits of this audit

- The H2 and H3 figures reuse 44 pilot runs on four services, made with grouped requests. The 1 ms settings were never measured, hence scenarios A and B.
- Six of the papers were searched for key passages, not read in full.
