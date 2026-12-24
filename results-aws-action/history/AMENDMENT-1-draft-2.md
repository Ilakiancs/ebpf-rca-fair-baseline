> **Superseded draft of 2026-12-24 (commit `de94926`), never in force.** Kept for the record; only the links were adjusted. The current text is [AMENDMENT-1.md](../AMENDMENT-1.md).

# Amendment 1 to the action study

**Draft 2, 2026-12-24. For review only, NOT in force, although it is committed on a review branch.** It takes effect only when the author approves a final version. No study run may start from this draft.

> **Known problem.** The t-test used for H1 and H2 does not keep its 5% error rate for a claim about the *average* of services whose effects differ and whose noise differs. The error rates below do not cover that case. Being investigated.

The registration,
[PREREG.md](../PREREG.md) (commit `a24b491`), stays as it was. Where the two differ, this file counts.

**No study run existed when this was written.** What had been seen is what `PREREG.md` lists: the pilot, the gate runs, which measure no latency
while a single pod is acted on, and short test runs in the local VM. Two more of those, again on payment, were made to test this amendment's code. Only their order,
validity and request counts were looked at, not their latencies.

**Why it was needed.** The author asked for an audit after registering ([AUDIT.md](../AUDIT.md)) and then for a final statistical review ([REVIEW.md](../REVIEW.md)). They found an error in the registered power of H2 and
weaknesses in H3 and in the wording of failed tests.

## What must be disclosed

1. **The registered power of H2 was wrong.** It said "about 0.87 or more". The right figure is **about 2% at best**. The old one pooled pilot runs
   in which frequent bursts were over-represented. When bursts are rare, `slices` named the worse pod for p99 in the pilot, and half the registered settings have rare bursts.
   The pilot table in `PREREG.md` already hinted at it. The assistant made this error.
2. **H3 is no longer tested.** It was registered as the third hypothesis and is now exploratory. No rule we tried keeps its error rate when the scores disagree in clusters, as they did in the pilot.
   This study can therefore **not** support the claim that eBPF is unnecessary.
3. **H2 was not changed to rescue it.** Its content, scores, settings and place after H1 are as registered.
4. **H3 went through three versions before this one**, all before any study data:

| Version | H3 | Why it was dropped |
| --- | --- | --- |
| Registered | Average of p99 and mean, after H2, p = 0 without disagreement | A loss on one goal could hide behind the other |
| Audit | Each goal on its own, next to H2 with Holm, with an "agreement rule" | The rule punished harmless disagreement |
| Draft 1 of this amendment ([kept here](AMENDMENT-1-draft-1.md)) | The same, with an imaginary "bad run" instead | No published basis; failed on new simulated cases |
| **Now** | Exploratory | |

## Changes, compared with the registration

| Topic | Registered | Now | Effect on a positive result |
| --- | --- | --- | --- |
| H1 | Both parts, one-sided 0.05, 16 runs | The same | None |
| Order of tests | H1, then H2, then H3, each at 0.05 | H1, then H2, each at 0.05 | None |
| H2 | Averaged over p99 and mean | The same comparisons, which reduce to `share` against `slices` on the mean and `slices` against `share` at p99 | None: the averaging only halved both numbers |
| H3 | Confirmatory, 5-point margin | **Exploratory**, estimated for each goal, no pass or fail | One claim fewer |
| Outcomes | Holds or fails | Holds, contradicted, inconclusive, or not tested | None |
| Size of an effect | Not covered | Reported apart from the test, against 5, 10 and 15% | None |
| Check of H1 | None | Randomisation test from the order of actions, reported only | None |
| Intervals | None | For every estimate | None |
| Single services | Not reported | Reversal reported for each of the eight, with a predefined 75% consistency threshold | None |
| Warm-up | None | 10 min for all services per machine, 60 s for the victim before each run | None expected; less noise |
| Order of actions | Random in every run | Run 2 of the D setting is run 1 backwards; the rest as registered | None expected; steady drift cancels |
| Machines | One | Two fresh ones, 36 runs each, balanced | None expected |
| Invalid runs | Repeated without limit | At most 3 attempts per cell | None |
| Missing data | Not covered | Rules below | Harder |
| Victim's own CPU limit | Used in the quota rule of the scores | Also reported per action | None |
| Halving | Reported | Decides whether claims may go beyond freezing | Harder |

Unchanged: the question, the 8 victims, the 8 settings, 72 runs, the loads, the actions, the latency measure, the scores and the seed.

## The tests

Each uses one value per victim, runs averaged within a setting and settings weighted equally, and a one-sided t-test at 0.05 on the 8 values.

1. **H1**: both parts needed. If it does not hold, nothing else is tested, and H2 is only described.
2. **H2**: both parts needed. Testing in this fixed order keeps the chance of any false claim at 5%.

**What is estimated.** The average over **these eight services on the two machines used**. H1: log ratio of latency between freezing one pod and the other, in the D setting. H2: difference in latency removed, over all eight settings.
Nothing here is a claim about other services or machines: for a wider population the error rate would be higher ([REVIEW.md](../REVIEW.md), section 1).

**A check that cannot change the outcome.** H1 is also tested by randomisation, from the random order of the actions alone. If it disagrees with the t-test, this is reported next to the result.

**Without eBPF (exploratory).** For p99 (`slices` minus E2) and the mean (`share` minus E1): average difference, 90% interval, the services in which the scores named different pods, the worst and best single run. No margin, no p-value, and no
conclusion that eBPF is or is not needed.

## Words for each result

| Outcome | When | What we may say |
| --- | --- | --- |
| **Holds** | Both parts pass | The effect exists on average in these eight services |
| **Contradicted** | A 90% interval lies wholly below 0 | The opposite was shown for that part |
| **Inconclusive** | Anything else | Not enough evidence either way. Never "there is no difference" |
| **Not tested** | H1 did not hold | Numbers only, no claim |

**Size is a separate question.** For each part we say whether the 90% interval shows the difference to be larger than, smaller than, or unclear against a limit. The main limit is **10%** for H1 and 5 points for H2, with 5% and 15%, and 2 and 10 points, next to
it. No limit can change an outcome, and an effect can hold and be too small to matter, or be unclear in size.

*Why 10%:* in the pilot's D setting it equals 4.3 points of latency removed at p99 and 5.5 on the mean, in line with the 5 points the author had set for H3. It is also less than two single 20 s readings can tell apart (17% and 10%). It is a judgement,
not a service-level objective.

These replace the section "What each result means" in `PREREG.md`, which read too much into a failed test:

| Result | Registered | Now |
| --- | --- | --- |
| H1 does not hold | "The pilot's pattern was chance or belongs to its four victims" | *Inconclusive*: the study could not tell, which is likely if the true effect is half the pilot's. *Contradicted*: the pattern does not carry over to these conditions. In both cases, publish it as a note and do not go on to Sock Shop |
| H2 does not hold | "These scores do not predict it" | Only if contradicted. If inconclusive: not shown |
| H3 | "eBPF earns its place here" or "are enough" | Neither can be concluded from this study |

## Does the reversal appear in single services?

H1 can hold on average while few services show it. So for each victim we report both halves of the reversal, from its own 6 blocks in the D setting:

- **shown**: both halves are above 0 in a one-sided t-test at 0.05;
- **same direction**: both averages point the predicted way, without that evidence;
- **no**: anything else.

We always give the count, for example "5 of 8 services", and say whether it meets a **predefined consistency threshold of 75%** (6 of 8, or 6 of 7 if a victim is lost). Below it, the effect is called "true on average, but not consistent across services", with the count.

This is description, not a further test: eight tests are not corrected for each other, and blocks of one run are not fully independent. With the pilot's effect, about 5 victims should come out as *shown* and 7 in the same direction, and the threshold is met in 96% of studies. If nothing is real, in 0.7%.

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

**Missing data.** An interrupted attempt does not count towards the 3. A cell without a valid run after 3 is given up. A victim without both D runs leaves H1, and one without all 9 runs leaves H2 and the comparison with eBPF. With fewer than
7 victims, a hypothesis is inconclusive. All 72 cells are run or given up before anything is shown.

**Halving.** Conclusions speak of *freezing* a pod. They may speak of *acting on* a pod only if halving its CPU shows both halves of the reversal too, with 90% intervals above 0.

## Checked by simulation

`python3 results-aws-action/validate_amendment.py` runs the study's own `decide()` on 4,000 simulated studies per case. Output: [validation.txt](validation-draft-2.txt). At a boundary a hypothesis is only just false, so it should be accepted in at most about 5% of studies.

| A hypothesis is false | Falsely accepted |
| --- | --- |
| Nothing is real | 0.4% |
| Only one half of H1 is real | 4.7% and 5.2% |
| H1 half real, H2 at the boundary | 4.8% |
| H1 real, H2 at the boundary | 5.5% |
| H1 reversed | 0% |

| If this is true | H1 holds | H2 holds | 75% threshold met |
| --- | --- | --- | --- |
| Like the pilot, 1 ms slices behave like 0.2 ms ones (A) | 98% | 2% | 96% |
| Like the pilot, `slices` names the short-slice pod at 1 ms (B) | 98% | 0% | 96% |
| Three quarters of the pilot's effect, A | 86% | 2% | 78% |
| Half of it, A | 45% | 1% | 39% |
| A quarter of it, A | 8% | 0% | 8% |

These replace the power figures in `PREREG.md`. The effect with spread requests is still unknown.

**Size will be harder to show than direction.** With the pilot's full effect, the p99 half is shown to be larger than 10% in 96% of studies, the mean half in only 37%.

## What the results will not cover

| | The study covers | It does not cover |
| --- | --- | --- |
| Services | These eight, from one demo application | Other services: they are not a random sample |
| Machines | The two `c6i.2xlarge` used | How much machines vary; other node types or kernels |
| Neighbours | Two synthetic pods, always busy, with fixed CPU patterns | How often real neighbours look like this |
| Latency | Small health-check requests: time to get a CPU and answer | **Latency of real user requests or of production** |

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

This study adds nothing to the question whether eBPF is needed beyond an estimate. If H1 does not hold, no new positive claim is left. If H1 holds and H2 does not, the finding is that the right answer changes with the goal. That two simple scores fail to predict how may only be added if H2 is contradicted; if it is inconclusive, that stays open.

## Time and cost

About 11.5 h of machine time: 10 h of runs and 1.5 h of set-up and warm-up. Roughly $4-5 at $0.34/h. The account's limit of 8 vCPUs means one machine after the other.

## Code

| File | Change |
| --- | --- |
| `scripts/run_action.py` | `--deployment`, warm-up, reversed order, 3 attempts per cell |
| `scripts/aws/run_action.sh` | `run 1` and `run 2`; refuses to start without this file |
| `analysis/action.py` | The tests, outcomes, sizes, single services, randomisation check and halving rule above; refuses runs made without this file |
| `results-aws-action/validate_amendment.py` | New: the simulations above; output in [validation.txt](validation-draft-2.txt) |
| `results-aws-action/audit.py` | New: the simulations of the audit |
| `results-aws-action/review_tests.py` | New: the simulations of the final review; output in [review.txt](../review.txt) |
