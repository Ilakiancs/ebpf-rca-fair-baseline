# Which pod should you act on? Pre-registration

Registered 2026-12-23 by the commit that adds this file, before any run that counts. The AI assistant proposed the design and
wrote the code. The author decided to use health checks as the only latency measure, set the margin in H3 and approved the
registration.

**What had been seen by then:** the culprit pilot, which motivated the study; the 8 gate runs below and 2 shortened ones in the
local VM, which measure no latency while a single pod is acted on; and 2 shortened study runs in the local VM, both on payment,
made to test the code. The analysis refused to show results for those two. We only checked that their files could be read.

## Question

When two pods slow a third one down, does the best pod to act on depend on whether you care about tail latency (p99) or
mean latency? If so, can telemetry that needs no eBPF tell you which pod to act on for each goal?

Studies of root-cause analysis usually score a method against one correct answer. If the best action changes with the
goal, a single correct answer does not exist, and that score can reward the wrong action.

## Why we think so

From the culprit pilot (`results-aws-culprit/`). **All of this was found after the fact, on four victims.** It
motivates the study and is not evidence for it.

Two pods shared a CPU with the victim: one ran in 5 ms bursts, the other in 0.2 ms slices but used more CPU.

| Runs | Freezing the short-slice pod helped more: p99 | p95 | mean |
| --- | --- | --- | --- |
| D, registered (16) | 1 | 8 | 15 |
| D, calibration round 1 (12) | 0 | 5 | 10 |
| D, calibration round 2, bursts half as often (12) | 9 | 12 | 12 |

Two simple scores, neither using eBPF, seem to match the two goals. Each cell counts the runs in which the score picked
the better pod to freeze:

| Score | Meaning | D, p99 | D, mean | C, p99 | C, mean |
| --- | --- | --- | --- | --- | --- |
| **share** | CPU use on the victim's CPU × priority | 1/16 | **15/16** | 16/16 | 16/16 |
| **slices** | share × mean time slice (N3 in the pilot) | **15/16** | 1/16 | 16/16 | 16/16 |

- `share` was invented while looking at these runs. Over 72 one-CPU runs with two busy pods
  (registered B, C and D, plus the C and D trials) it picked the better pod for mean latency in 67.
- `slices` failed for p99 when bursts were rare (3 of 12 in round 2) or the CPU almost full (2 of 4).

**Why it could be true.** The mean rises with how much CPU the others take. The tail rises with how long a single wait can
be. Queueing theory says much the same, so the effect alone will not surprise everyone. The contribution has to be that
it happens between real pods, that it changes which action is right, and that it breaks single-label scoring.

## Hypotheses

Tested in this order, each only if the one before it holds, one-sided at 0.05.

- **H1, the best action flips.** In the pilot's D setting, freezing the burst pod gives lower p99, **and** freezing the
  short-slice pod gives lower mean latency. Both parts must hold.
- **H2, matching the score to the goal helps.** Using `slices` for p99 and `share` for mean removes more latency than using
  `slices` for both, **and** more than using `share` for both.
- **H3, eBPF is not needed for this.** That pair removes at most 5 percentage points less latency than the eBPF pair:
  blame from waits over 1 ms (E2) for p99 and all blame (E1) for mean. The margin is a judgement, the largest loss we call
  unimportant. The author set it on 2026-12-23, before any study run.

## Design

**Testbed.** One `c6i.2xlarge`, k3s, Online Boutique v0.10.7 with 30 users. CPU layout as in the pilot: victim and both
competing pods share CPU 0, collectors and probe have their own core.

**Victims.** Eight, as in Block Q: ad, cart, checkout, currency, payment, productcatalog, recommendation and shipping.
The pilot had four, too few to generalise over victims.

**Competing pods.** Neither is called the culprit; which one matters is what we measure. Both have equal priority, and
names and roles are drawn at random per run.

| Factor | Level 1 | Level 2 |
| --- | --- | --- |
| Burst pod: 5 ms on, then off for | 15 ms | 35 ms |
| Short-slice pod: slice length | 0.2 ms | 1 ms |
| Short-slice pod: CPU use | 0.20 | 0.32 |

That gives 2 × 2 × 2 = 8 settings. The pilot's D setting is 15 ms, 0.2 ms, 0.32.

| Part | Settings | Runs |
| --- | --- | --- |
| 1. Confirm (H1) | D setting only | 8 victims × 2 = 16 |
| 2. Map (with part 1: H2, H3) | the other 7 | 8 victims × 7 = 56 |

**72 runs**, in one random order with seed 20261223.

**Actions.** Five: do nothing; freeze the burst pod; freeze the short-slice pod; halve the CPU of the burst pod
(`cpu.max`, set to half of what the pod used in step 2 below); halve the CPU of the short-slice pod. Halving is closer to what
an operator would do.

**One run, about 7.5 min.**

1. 20 s baseline.
2. 45 s with both pods busy. Every score is computed from this window only.
3. Three blocks. Each block holds all five actions once, in random order, 20 s each with 4 s of normal contention between.
4. 10 s cool-down.

Each reading starts 1 s after its action and lasts about 17 s, roughly 1,700 requests, so a single p99 rests on about 17 of them.

**Loads.** The sleep times in `loads.json` were tuned on the gate node and stay fixed. If the short-slice pod is more than 10% off
its target in a study run, the run counts and the difference is reported.

**Invalid runs** are kept, marked as such, and repeated until the cell is filled. The runner decides this without looking at
latency values. A run is invalid if more than 1% of the requests in any reading fail, a pod was already busy in the baseline
(over 0.02 cores), a freeze did not take hold, a step ran more than 1 s late, a container restarted, a helper process died,
or the victim's CPU set was changed. An interrupted study resumes with the missing runs, on a new node of the same type if
necessary.

Repeating every action three times within a run fixes the pilot's weakest point, where each action was measured once.
There, one p99 reading varied by about 6% between two identical phases of a run.

**Time and cost.** About 9 h of runs plus set-up: roughly $3-4 at $0.34/h.

## Measurement

**Latency.** fortio gRPC health checks at 100 requests/s, as in the pilot, with one change: requests are **spread out**
(`-uniform -jitter`). fortio starts its 8 connections together, so the pilot's requests came in groups of 8 every 80 ms and
partly queued behind each other. Arrivals measured in the local VM on 2026-12-23:

| Timing | Other requests sent within 1 ms of a request |
| --- | --- |
| as in the pilot | 7.0 |
| `-jitter` alone | 1.0 |
| `-uniform -jitter` | 0.1 |

In the gate runs on AWS, grouping raised p99 by a factor of 1.53 and mean latency by 2.70. So **the pilot's effect sizes may
not carry over**, and the power figures below, which come from them, are a guide only.

**Latency removed** by an action = 1 − (latency with the action ÷ latency with nothing done). Per run, p99 and mean are
geometric means over the three blocks.

**Comparing two methods** uses the difference in latency removed by the pods they name. The best possible action cancels out
of that difference. Regret (best action minus chosen action) is also reported, but never tested directly: the best of
several noisy readings is biased upwards. For regret, two blocks pick the best action and the third measures it, over all
three splits.

A method that answers "nobody", or names a pod that was not acted on, is scored as doing nothing. Quota and abstention rules
are the pilot's, unchanged. `share` abstains below 3 times its largest healthy value or below 0.02 cores (the largest healthy
value in the pilot was 0.009).

## Analysis

The victim is the unit. Runs are averaged per victim, then a one-sided t-test is run on the 8 victim values. The analysis is run
once all 72 valid runs are in. Its `--unfinished` option, which shows partial results, will not be used on study runs before that.

- **H1:** log ratio of latency, burst pod frozen to short-slice pod frozen, part 1 only. Both parts at 0.05; needing both
  costs no extra error.
- **H2, H3:** difference in latency removed by freezing, averaged over p99 and mean, all 72 runs. The 7 settings run once per
  victim and the D setting twice; settings are weighted equally.
- **Reported without tests:** how often a check in the style of CPI² (did acting on the named pod lower latency by more than
  the spread of the run's three "do nothing" readings?) accepts both pods; how `slices` and `share` rank for each goal; the
  map of which action is best by setting and goal; p95; halving instead of freezing; CPU work lost by halving a pod; plain
  CPU use (N1) as a baseline; CPU cost of each collector; results without each victim.

**Chance of confirming H1**, simulated from the pilot's effect sizes and variation:

| True effect, compared with the pilot | p99 part | Mean part | Both |
| --- | --- | --- | --- |
| Same | 1.00 | 1.00 | 1.00 |
| 75% | 0.99 | 0.95 | 0.94 |
| 50% | 0.86 | 0.71 | 0.61 |

These are optimistic: the effect was picked because it looked large, and the variation comes from four victims. Resampling the 44
pilot runs with D-type loads gives about 0.87 or more for H2 and near 1.00 for H3, with the same warning.

## What each result means, decided now

- **H1 holds:** the right pod to act on depends on the goal. Repeat on Sock Shop and on a second kernel before
  submitting a paper.
- **H1 fails:** the pilot's pattern was chance or belongs to its four victims. Stop there, and publish the null result as a note
  in this repository.
- **H1 holds, H2 fails:** the best action flips but these scores do not predict it. Report that. New scores need new data.
- **H2 holds, H3 fails:** eBPF earns its place here. Say so plainly, since it would limit the first paper's message.
- **H2 and H3 hold:** two scores from `/proc`, chosen by goal, are enough in these settings.

## Gates

Run before registering. Gate runs are kept but do not count. If one had failed, the design would have changed.

1. **All eight victims answer health checks** at 100 requests/s with no failures. Four are new here.
2. **Contention is real:** for every victim, freezing both pods cuts p99 by at least a third, in the D setting.
3. **The effect of grouped requests is known:** the same runs also measure the pilot's timing. This is reported, not passed or
   failed; if it repeats on AWS, the pilot's write-up needs a correction note.
4. **Loads are as intended:** CPU use of the short-slice pod within 10% of its target. Tuned on CPU use alone, never on latency.
5. **Halving works:** `cpu.max` cuts the pod's CPU use to 45-55%, and undoing it restores the load within 2 s.
6. **Nothing breaks:** no restarts; collectors together below 10% of one CPU.

No gate run may be used to compare the two pods or the methods. Gate runs therefore measure no latency while a single pod is
acted on, and the analysis shows nothing for the study until all 72 runs are in. The pilot did compare methods on its smoke
runs, and one abstention threshold was changed as a result.

### Results, AWS, 2026-12-23

One D-setting run per victim on a `c6i.2xlarge`, kernel 7.0.0-1021-aws. All 8 runs are valid. Output: [gates.txt](gates.txt);
runs: [`timing-check/`](../results-aws-culprit/timing-check).

| Gate | Result |
| --- | --- |
| 1. Victims answer | **Pass.** 0 of 170,880 requests failed |
| 2. Contention is real | **Pass.** Freezing both pods cuts p99 by 68-90% |
| 3. Grouped requests | Reported: p99 × 1.53 (1.16 to 2.58 by victim), mean × 2.70 (1.96 to 3.70) |
| 4. Loads as intended | **Pass.** Within 2.1% of the target |
| 5. Halving works | **Pass.** 50% of the CPU use left; load back to at least 99% |
| 6. Nothing breaks | **Pass.** No restarts; collectors at most 2.2% of one CPU |

- The grouped-request effect repeats on AWS, so by gate 3 the pilot's write-up needed a correction note, published in release
  1.6.1. For the pilot's own four victims it is p99 × 1.60 and mean × 2.75.
- The eBPF blame totals agree with `perf` within 1.2% (limit 5%).
- With nothing done, payment's p99 fell from 6.0 to 3.4 ms over its three blocks. The random order within blocks is there for
  this, but it adds noise. ad had a p99 of 39 ms in its healthy baseline; no hypothesis uses baseline latency.

## Is it new?

Reviewed on 2026-12-23: **yes, with a narrower claim.** About 15 papers were searched for key passages. The
four closest (CoTail, CPI², R2Act, SchedBlame) were then read end to end by the AI assistant; none makes our point.

- **Already published:** that the best fix can depend on the metric, and regret from measured fixes, for one metric (both
  CoTail, arXiv 2609.05425), checking a culprit by acting on it (CPI²), and the link between time slices and the tail.
- **Not found:** that the best *pod* to act on differs between p99 and mean, that the usual check (did acting on it help?)
  accepts both answers, and that the ranking of methods reverses with the goal.

**Biggest risk:** a reviewer says "mean follows load and tail follows burst length, we knew that". So the paper should lead with
what it does to the scoring of root-cause methods, not with the effect.

## Known limits

- Synthetic competing pods, one application, one node type, one kernel.
- Health checks are small requests. They measure waiting for a CPU, not the latency of real user requests. The author decided
  on 2026-12-23 to keep them as the only latency measure, so claims must be worded as "p99 and mean latency of small requests
  to the victim", not as user-visible latency.
- The victim is given, and only CPU contention between two pods is studied.
- Freezing and halving are tested one pod at a time, never both. Trying each pod in turn is how we measure, not something we
  recommend for production: CPI² rejected it because it disturbs innocent tasks.
- E1 is not SchedBlame. E1 charges a pod only for the time it ran while the victim waited. SchedBlame charges the whole time
  slice if the victim is waiting at its end, which should favour naming pods with long slices. Results for E1 do not carry
  over.

## Code

Written and tested in the local VM on 2026-12-23, then used for the gates on AWS the same day. Changes made after
the gates, none of them to a hypothesis or to how a run works: `analysis/action.py` has the noise margin in the CPI²-style
check and a self-test for it, and `run_action.sh run` also refuses to start without `loads.json`.

| File | What it does |
| --- | --- |
| `scripts/run_action.py` | Calibrates the loads, runs the gates and the study. Reuses the pilot's runner without changing it |
| `scripts/aws/run_action.sh` | `gates` (about 1.5 h), then `run` (about 9 h), which refuses to start without `PREREG.md` |
| `analysis/action.py` | Hypotheses, tables and gate checks; `--selftest` runs it on synthetic studies with known answers |

The sleep times of the loads are found on the AWS node by `calibrate` and saved in `loads.json`, which is
registered together with this file.
