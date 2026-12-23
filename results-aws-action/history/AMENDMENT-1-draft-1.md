> **Superseded draft of 2026-12-23, never in force.** Kept for the record; only the links were adjusted. The current text is [AMENDMENT-1.md](../AMENDMENT-1.md).

# Amendment 1 to the action study

**Draft of 2026-12-23. Not in force until the author approves it and it is committed.** The registration,
[PREREG.md](../PREREG.md) (commit `a24b491`), stays as it was. Where the two differ, this file counts.

**No study run existed when this was written.** What had been seen is what `PREREG.md` lists: the pilot, the gate runs, which measure no latency
while a single pod is acted on, and short test runs in the local VM. Two more of those, again on payment, were made to test this amendment's code. Only their order,
validity and request counts were looked at, not their latencies.

**Why it was needed.** The author asked for an audit after registering ([AUDIT.md](../AUDIT.md)). It found an error in the registered power of H2 and
weaknesses in H3 and in the wording of failed tests.

## What must be disclosed

1. **The registered power of H2 was wrong.** It said "about 0.87 or more". The right figure is **about 3% at best**. The old one pooled pilot runs
   in which frequent bursts were over-represented. When bursts are rare, `slices` named the worse pod for p99 in the pilot, and half the registered settings have rare bursts.
   The pilot table in `PREREG.md` already hinted at it. The assistant made this error.
2. **H3 no longer waits for H2, and this was decided after finding out that H2 will probably fail.** It makes H3 easier to reach. The reason is that the two ask
   different things: whether matching helps, and whether eBPF is needed. Without the change, the second question would almost never be answered.
3. **H3 itself became harder to pass.** It must now hold for p99 and for the mean separately.
4. **H2 was not changed to rescue it.** Its content, scores and settings are as registered.

## Changes, compared with the registration

| Topic | Registered | Now | Effect on a positive result |
| --- | --- | --- | --- |
| H1 | Both parts, one-sided 0.05, 16 runs | The same | None |
| Order of tests | H1, then H2, then H3 | H1, then H2 and H3 side by side with Holm's correction | H3 easier to reach, H2 harder (0.025 unless H3 has passed) |
| H2 | Averaged over p99 and mean | The same comparisons, which reduce to `share` against `slices` on the mean and `slices` against `share` at p99 | None: the averaging only halved both numbers |
| H3 | At most 5 points lost on the average of p99 and mean | At most 5 points lost at p99 **and** at most 5 on the mean | Harder |
| Methods that never disagree | p = 0 | One imaginary bad run is added first (see below) | Harder |
| H3 when the two pods hardly differ | Could pass | Cannot pass if always naming the worse pod would lose 5 points or less | Harder |
| Outcomes | Holds or fails | Holds, contradicted, too small to matter, inconclusive, or not tested | None |
| Intervals | None | For every estimate | None |
| Single services | Not reported | Reversal reported for each of the eight | None |
| Warm-up | None | 10 min for all services per machine, 60 s for the victim before each run | None expected; less noise |
| Order of actions | Random in every run | Run 2 of the D setting is run 1 backwards; the rest as registered | None expected; steady drift cancels |
| Machines | One | Two fresh ones, 36 runs each, balanced | None expected |
| Invalid runs | Repeated without limit | At most 3 attempts per cell | None |
| Missing data | Not covered | Rules below | Harder |
| Victim's own CPU limit | Used in the quota rule of the scores | Also reported per action | None |
| Halving | Reported | Decides whether claims may go beyond freezing | Harder |

Unchanged: the question, the 8 victims, the 8 settings, 72 runs, the loads, the actions, the latency measure, the scores, the seed and the 5-point margin.

## The tests

Each uses one value per victim, runs averaged within a setting and settings weighted equally, and a one-sided t-test on the 8 values.

1. **H1** at 0.05, both parts needed. If it does not hold, nothing else is tested. H2 and H3 are then only described.
2. **H2 and H3** with Holm's correction: the one with the smaller p-value at 0.025, and if that passes, the other at 0.05. Each needs both of its parts, so its p-value is
   the larger of the two. Testing them only after H1 and with Holm keeps the chance of any false claim at 5% overall.

**What is estimated.** The average over these eight services, on this node type and kernel. H1: log ratio of latency between freezing one pod and the other, in the D setting. H2
and H3: difference in latency removed, over all eight settings. Nothing here generalises to other services by itself.

**The imaginary bad run in H3.** If both methods always name the same pod, all differences are exactly 0 and a t-test is meaningless. So before testing, we add one
run in which our score named the worse pod, at the cost of the largest gap between the two pods seen in the study, to a victim in the middle of the ranking. This is always
done, not only when there is no spread. The estimate and the interval are shown without it.

*The audit had proposed another rule, based on how often the methods disagree. It was dropped before any data because it also punished harmless
disagreement: with our method 8 points better in 30% of runs, it passed 1% of the time.*

**Sensitivity.** H3 is also shown at margins of 2 and 10 points, and pairs averaged over p99 and mean as registered. Neither can change the outcome.

## Words for each result

Intervals leave out the same 5% or 2.5% on each side as the test.

| Outcome | When | What we may say |
| --- | --- | --- |
| **Holds** | The test passes | H1, H2: the effect exists on average in these services. H3: without eBPF, less than 5 points are lost |
| **Contradicted** | An interval lies wholly on the other side: below 0 (H1, H2) or below -5 points (H3) | The opposite was shown |
| **Too small to matter** (H1, H2) | An interval includes 0 and lies within ±10% (H1) or ±5 points (H2) | Any difference is small. Not "there is none" |
| **Inconclusive** | Anything else | Not enough evidence either way |
| **Not tested** | H1 did not hold | Numbers only, no claim |

**H3 asks about "not worse", so its failure never means that eBPF is better.** Superiority needs its own evidence: "eBPF is better" only if the interval lies wholly below 0, and "better by more than 5 points" only if it lies wholly below -5.
Both "not worse by 5 points" and "eBPF is better" can be true at once, and then both are reported. If the interval lies wholly above 0, the scores without eBPF are better.

The ±10% for H1 is a judgement made now: it is less than one 20 s reading of p99 can resolve (about 12%).

These replace the section "What each result means" in `PREREG.md`, which read too much into a failed test:

| Result | Registered | Now |
| --- | --- | --- |
| H1 does not hold | "The pilot's pattern was chance or belongs to its four victims" | Depends on the outcome. *Inconclusive*: the study could not tell, which is likely if the true effect is half the pilot's. *Too small* or *contradicted*: the pattern does not carry over to these conditions. In every case, publish it as a note and do not go on to Sock Shop |
| H2 does not hold | "These scores do not predict it" | Only if contradicted or too small. If inconclusive: not shown |
| H3 does not hold | "eBPF earns its place here" | Only if superiority is shown. Otherwise: we could not show that eBPF is unnecessary |

## Does the reversal appear in single services?

H1 can hold on average while few services show it. So for each victim we report both halves of the reversal, from its own 6 blocks in the D setting:

- **shown**: both halves are above 0 in a one-sided t-test at 0.05;
- **same direction**: both averages point the predicted way, without that evidence;
- **no**: anything else.

If H1 holds but fewer than 6 of 8 victims point the predicted way in both halves, we say "true on average, not of most of these services". This is
description, not a further test: eight tests are not corrected for each other, and blocks of one run are not fully independent. If the pilot's effect is real, about 5 victims should come out as *shown* and 7 in the same direction. If there is no effect, about 0.4 and 2.

## Warm-up, order and machines

**Warm-up.** In the gate runs payment got faster even with both pods frozen, and ad began with a p99 of 39 ms.
In the local VM, freshly started and with no competing pods, ad's p99 fell from 422 ms to a steady 2 ms within about 7 minutes. So 10 minutes should be enough for ad.

**Warm-up is only part of it. Both services were also being stopped by their own CPU limit** (0.3 cores for ad, 0.2 for payment), which a starting service hits more often. In the gate
runs this explains the outliers: ad was stopped for 11.8 ms per s in the baseline with the 39 ms and not at all later on; payment for 1.6 ms per s in its slow first
block and not at all in the next two. currency is stopped a little throughout (up to 1.7 ms per s). In the slower VM, payment kept hitting its limit for all 13 minutes.

The limits belong to the application and stay as they are. The analysis reports, for each victim and action, how long it was stopped by its own limit. No reading is left out because of
it: freezing a neighbour may itself change how often the limit is hit, so leaving readings out could create an effect.

**Order.** Reversing run 1 for run 2 cancels any steady drift within a victim. It does not cancel a single early spike, which is what the warm-up is for.

**Balance over the two machines**, fixed by the seed and checked by the analysis for H1:

| | Machine 1 | Machine 2 |
| --- | --- | --- |
| Runs | 36 | 36 |
| D setting, per victim | 1 | 1 |
| D setting, original order / reversed | 4 / 4 | 4 / 4 |
| Each other setting | 4 victims | 4 victims |
| Runs per victim | 4 or 5 | 5 or 4 |
| Each level of each load factor | 16 or 20 | the same |

So a difference between the machines cannot pass for a difference between victims in H1, or between settings. H1 is also shown per machine, without a test: two machines are too few
to estimate how much machines vary. If a machine is lost, its remaining runs move to a new one, and this is reported.

**Missing data.** An interrupted attempt does not count towards the 3. A cell without a valid run after 3 is given up. A victim without both D runs leaves H1, and one without all 9 runs leaves H2 and H3. With fewer than
7 victims, a hypothesis is inconclusive. All 72 cells are run or given up before anything is shown.

**Halving.** Conclusions speak of *freezing* a pod. They may speak of *acting on* a pod only if halving its CPU shows both halves of the reversal too, with 90% intervals above 0.

## Checked by simulation

`python3 results-aws-action/validate_amendment.py` runs the study's own `decide()` on 4,000 simulated studies per case, in about a minute. At a boundary a hypothesis is only just false, so it
should be accepted in at most 5% of studies.

| A hypothesis is false | Falsely accepted |
| --- | --- |
| Nothing is real | 0.2% |
| Only one half of H1 is real | 4.6% and 5.5% (about 5% expected) |
| H1 half real, H2 and H3 at the boundary | 5.2% |
| H2 at the boundary | 4.6% |
| H3 at the boundary: p99, mean, rare large misses, every second setting | 0.6% to 3.1% |
| H2 and H3 both at the boundary, either one accepted | 3.8% |
| Pods 3 points apart, so that H3 cannot tell anything | 0% |
| **H1: a few services strongly the other way, zero on average** | **12.4%** |
| **H3: all losses in a few services, 20 / 50 points** | **10.9% / 41.9%** |

**The last two rows are limits that no test on eight services removes.** That is why every result comes with single services, results without each victim, and the limit to these eight.

| If this is true | H1 holds | H2 holds | H3 holds |
| --- | --- | --- | --- |
| Like the pilot, 1 ms slices behave like 0.2 ms ones (A) | 98% | 3% | 98% |
| Like the pilot, `slices` names the short-slice pod at 1 ms (B) | 98% | 0% | 24% |
| Half the pilot's effect in H1, A | 46% | 1% | 46% |
| A quarter of it, A | 8% | 0% | 8% |
| Both methods always agree, H1 certain | 100% | 100% | 100% |
| H3 true loss 1 / 2 points on the mean, H1 certain | 100% | 100% | 99% / 85% |

These replace the power figures in `PREREG.md`. The effect with spread requests is still unknown.

## What is new, stated more carefully

**Claim:** when two pods slow a third one at once, *which pod to act on* can differ between p99 and mean latency, and a check that only asks whether acting helped accepts both. We found no paper that shows this. The search is not exhaustive.

**Not our claim:**

| Work | What it already has | What it does not show |
| --- | --- | --- |
| CoTail (arXiv 2609.05425) | The best action can depend on the metric; its tables hold a case where tails of internal stages and mean latency favour different actions; regret from measured fixes | Which of several neighbours to act on. Its actions protect the victim |
| Murphy (SIGCOMM 2023) | Diagnosis among many candidates, and a score that accepts near misses | Acting on candidates and measuring; dependence on the latency goal |
| CPI² (EuroSys 2013) | Checking a suspect by throttling it | That the check can accept two suspects whose order depends on the goal |
| R2Act (arXiv 2607.04623), ORCA-bench (arXiv 2607.28545), MicroRemed (arXiv 2511.01166) | Scoring that accepts several right answers | That the goal decides which answer is right |
| Queueing theory | The best scheduling rule for the mean is often not the best for the tail | What this does to finding the culprit between real pods |

CoTail, CPI² and R2Act were read in full, the others only in part.

If H1 does not hold, no new positive claim is left. If H1 holds and H2 does not, the finding is that the right answer changes with the goal and two simple scores do not predict how.

## Time and cost

About 11.5 h of machine time: 10 h of runs and 1.5 h of set-up and warm-up. Roughly $4-5 at $0.34/h. The account's limit of 8 vCPUs means one machine after the other.

## Code

| File | Change |
| --- | --- |
| `scripts/run_action.py` | `--deployment`, warm-up, reversed order, 3 attempts per cell |
| `scripts/aws/run_action.sh` | `run 1` and `run 2`; refuses to start without this file |
| `analysis/action.py` | The tests, outcomes, single services and halving rule above; refuses runs made without this file |
| `results-aws-action/validate_amendment.py` | New: the simulations above; output in [validation.txt](validation-draft-1.txt) |
| `results-aws-action/audit.py` | New: the simulations of the audit |
