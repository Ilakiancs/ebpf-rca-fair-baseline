# Amendment 1, draft 3 (superseded)

> **Superseded on 2026-12-24 by [the final text](../AMENDMENT-1.md)**, before any study run. Kept word for word below, except that links were adjusted. Its code is commit `43de69c`, its simulations are in [validation-draft-3.txt](validation-draft-3.txt).
> The author approved its design, and asked for two safeguards: both tests must confirm H1, and all 32 main runs must be there.


**Status: draft 3, 2026-12-24, NOT in force.** It takes effect only when the author approves it and this line is changed to begin with "Status: in force". Until then the runner refuses to start study runs.

The registration, [PREREG.md](../PREREG.md) (commit `a24b491`), stays as it was. Where the two differ, this file counts.

**No study run exists.** What had been seen is what `PREREG.md` lists: the pilot, the gate runs, which measure no latency while a single pod is acted on, and short test runs of the code. The test runs for this amendment are listed under
[Checks](#checks). Nobody looked at their latencies.

## In short

| | Registered | Now |
| --- | --- | --- |
| **H1**, the best pod to act on flips with the goal | t-test on 8 averages, 2 runs per service | **Banerjee's method (1960)**, 4 runs per service. The only hypothesis that is tested |
| **H2**, matching the score to the goal helps | Tested after H1 | Exploratory |
| **H3**, eBPF is not needed | Tested after H2 | Exploratory |
| **Runs** | 72 on one machine | **88 on four machines**, each service once per machine in the D setting |

## What must be disclosed

1. **The test of H1 was changed after registration, before any study run.** The registered t-test can accept "on average over these eight services" falsely in up to 25% of studies when one service differs and is also noisy ([COMMON-MEAN.md](../COMMON-MEAN.md)). An outside reviewer found this. The assistant had
   first defended the test with a wrong argument ([REVIEW.md](../REVIEW.md), section 1).
2. **Two more runs per service raise the chance of confirming H1.** This comes from more measurement, not from a weaker test, and was decided without study data.
3. **The registered power of H2 was wrong:** about 2% at best, not "about 0.87 or more". H2 has the same fault as H1's old test, and no valid test exists for it, because seven of its eight settings are run once.
4. **H3 is no longer tested.** This study can **not** support the claim that eBPF is unnecessary.
5. **Four machines instead of two is new in draft 3** and goes beyond what the author had approved. The reason is under [Are the runs independent?](#are-the-runs-independent)
6. The assistant that designed the study also wrote the code, the simulations and this text.

### Earlier versions, all before any study data

| Version | H1 | H2 | H3 | Why it was replaced |
| --- | --- | --- | --- | --- |
| Registered | t-test | Tested, wrong power figure | Tested on the average of p99 and mean | Audit |
| Audit ([AUDIT.md](../AUDIT.md)) | t-test | Tested with Holm | Each goal on its own, "agreement rule" | The rule punished harmless disagreement |
| [Draft 1](AMENDMENT-1-draft-1.md) | t-test | Tested with Holm | "Bad run" rule | No published basis, failed on new cases |
| [Draft 2](AMENDMENT-1-draft-2.md) | t-test | Tested after H1 | Exploratory | H1's and H2's test was not valid for the claim |
| **Draft 3** | Banerjee, 4 runs | Exploratory | Exploratory | |

## The test of H1

For each service and D-setting run, the value is the log ratio of latency between freezing one pod and freezing the other, averaged over the run's three blocks. It is positive if H1 is right. H1 has two halves: p99 (freezing the burst pod is better) and mean (freezing the short-slice pod is better).

For service *i* with nᵢ runs, average x̄ᵢ and variance sᵢ², the interval for the average over the eight services is

> mean(x̄ᵢ) ± (1/8) · √( Σ tᵢ² sᵢ² / nᵢ ), with tᵢ from Student's t with nᵢ − 1 degrees of freedom.

This is equation 10 of [Banerjee (1960)](https://dspace.isical.ac.in/items/466c5e61-19d1-454c-9f72-733591165967) with all cᵢ = 1/8, unchanged. Compared with the scan of the paper, line by line:

| | Paper | Code (`interval()` in `analysis/action.py`) |
| --- | --- | --- |
| Degrees of freedom | nᵢ − 1 for each group on its own, never pooled | The same: 3 with four runs, 2 with three |
| Critical value | Two-sided: the interval covers the truth with at least the chosen probability | 90% interval: t = 2.353 (4 runs), 2.920 (3 runs). 95% interval: 3.182, 4.303 |
| Guarantee | For any means and any variances, normal values, independent samples | Simulated worst case 5.1% per side, within simulation error of 5% |
| One side only | Not in the paper | Follows from symmetry: the error is split equally, so each side of the 90% interval errs in at most 5% |

### Two thresholds, for two different statements

| Outcome | Rule | Level | Why |
| --- | --- | --- | --- |
| **Holds** | **Both** halves: the lower end of the **90%** interval is above 0 | 0.05 per half | Both are needed, so no correction: H1 is false if either half is, and that half passes in at most 5% |
| **Contradicted** | **Either** half: the upper end of the **95%** interval is below 0 | 0.025 per half | One is enough, so two chances to err: 2 × 0.025 = 0.05 (Bonferroni) |
| **Inconclusive** | Anything else | | Never "there is no difference" |

Draft 2 used 0.05 for both. It said "contradicted" falsely in up to 9.4% of studies. Each statement now errs in at most 5%. The two cannot both be made, but at an effect of exactly 0 either would be wrong. Together that is at most 7.5% if one half is exactly 0, and 3.8 to 4.0% in the worst case simulated here.

**Fewer than four runs.** A service needs at least 3 valid D runs, each on a different machine, and then uses its own nᵢ and tᵢ. With fewer than 7 such services H1 is inconclusive.

**What the claim covers.** H1 is about the average over **these eight services on the four machines used**. One check decides whether we may say more, see the next section.

## Are the runs independent?

Banerjee's proof needs independent runs. This is where the design had to change.

**The reviewer's figures reproduce.** Seven services at +c, one at −7c with five times the noise, four runs:

| | Reviewer | Rebuilt here |
| --- | --- | --- |
| Independent runs | 2.85% | 2.93% |
| Correlation 0.5 between runs on the same machine | 7.05% | 7.00% |

The two scripts did not reach the assistant. These are reconstructions that match the figures, so other details may differ.

| Assumption | Reviewer's simulation, as rebuilt | This study |
| --- | --- | --- |
| Runs per service and machine | 2 on each of 2 machines | **1 on each of 4 machines** |
| A machine's effect | Separate for every service | May also be common to all services, which is worse |
| Order | None | Random per machine, actions random per block |
| Noise | 5 to 1 between services | Pilot: up to about 30 to 1 |

**Across machines.** With two machines, each service is run twice on each. If a machine makes its two runs alike, four runs are worth less than four. **With four machines no service is ever repeated on a machine**, and this problem is gone by design:

| False "holds", by correlation on a machine | 2 machines, own effect per service | **4 machines** | 2 machines, common to all services | **4 machines** |
| --- | --- | --- | --- | --- |
| 0 | 2.9% | 2.8% | 2.9% | 2.9% |
| 0.1 | 3.5% | 2.9% | 9.7% | 5.8% |
| 0.25 | 5.1% | 2.9% | 16.6% | 9.7% |
| 0.5 | **7.0%** | **2.9%** | 25.0% | **15.3%** |
| *0.5, one value per machine* | *5.0%* | *5.0%* | *5.3%* | *5.2%* |

**One problem remains** in the last column: a machine that shifts *all* services the same way. No number of services helps against that. So there is a second, standard test:

> **Check, one value per machine.** Every machine runs every service once, so its average over the eight services measures the same thing as any other machine's. An ordinary t interval (3 degrees of freedom) on these four averages is valid whatever the runs of a machine have in common.

- If it also holds in both halves, we may say the result **is not tied to the machines used**.
- If not, the claim is limited to **the four machines used**, and says so in its first sentence.
- It cannot change the outcome of H1. It costs little: 90% against 92% at half the pilot's effect.

**Why the correlation should be small.** Each value compares two actions taken within minutes in the same run, so anything that slows both equally cancels. This is an argument, not a measurement: the pilot used one machine, so nothing here can tell how much machines differ.

**Within a machine, over time.**

| Threat | Protection | False "holds" if it happens (5% allowed) |
| --- | --- | --- |
| Steady drift within a run, latency falling by 43% | Actions in random order; runs 2 and 4 are runs 1 and 3 backwards | 0.7% |
| The same drop, early in the run | 10 min and 60 s warm-up | 0.5% |
| 5, 10 or 20% of an action left in the next reading | 4 s of normal load between actions, random order | 1.6% at most; it shifts the average by at most 0.005 |
| A machine state shared by all services, gone after about 1 run | Order of runs drawn for each machine | 1.9% |
| The same, lasting about 3 runs | The same | 4.6% |
| The same, lasting about 10 runs, half of all noise | One value per machine | **9.7%**, with the check **4.2%** |

43% is what payment's p99 lost during one gate run, the largest drift we have seen. The rows on drift and carry-over use the study's real order of actions.

**What the pilot says about time:** in its 16 D runs on one machine over four hours, a run was not like the one before it (correlation −0.10 for p99, −0.13 for the mean; chance alone gives about −0.5 to +0.3). It shows no trend, but 16 runs would only reveal a strong one. The study reports the correlation with time as well.

**A flaw in draft 2, fixed:** both machines used the same shuffle, so the runs of a service came at related times on each. The order is now drawn for each machine.

## Reported next to H1, without any effect on the outcome

- **One value per machine**, see above.
- **The random order alone:** a randomisation test. Exact if the two actions never differ.
- **The registered t-test.** A small p only means "not all of the eight effects are zero or negative".
- **Size:** whether the 90% interval shows the effect to be larger than, smaller than or unclear against **10%**, with 5% and 15% next to it. 10% is a judgement, see [REVIEW.md](../REVIEW.md), section 4.
- **Single services:** from its own four runs, each service is *shown* (both halves above 0, t-test at 0.05), *same direction*, or *no*. The count is always given, and whether it meets the **predefined 75% threshold** (6 of 8). Below it, the effect is called "true on average, but not consistent across services".
- **Halving:** conclusions speak of *freezing* a pod. They may speak of *acting on* a pod only if halving its CPU gives both halves of H1 too, by the same method.
- **The victim's own CPU limit:** how long it stopped the victim, per action. Nothing is left out because of it.

## Exploratory: H2 and H3

Averages over the services and the value of every service. **No interval, no p-value, no pass or fail**, because no valid test exists with one run per setting.

- **H2:** `share` against `slices` on the mean, `slices` against `share` at p99, and in how many services matching won.
- **H3:** `slices` against E2 at p99, `share` against E1 on the mean, where the scores named different pods, the worst and best single run. No conclusion that eBPF is or is not needed.

## Design

| | Machine 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- |
| Runs | 22 | 22 | 22 | 22 |
| D setting, every service | 1 | 1 | 1 | 1 |
| D setting, first order / backwards | 4 / 4 | 4 / 4 | 4 / 4 | 4 / 4 |
| Each other setting | 2 services | 2 | 2 | 2 |
| Runs per service | 2 or 3 | 2 or 3 | 2 or 3 | 2 or 3 |

Every machine is a new `c6i.2xlarge`, launched for its part and terminated after it. The account's limit of 8 vCPUs means one after the other. Runs 3 and 4 of a service get a new random order and its mirror image. Everything is fixed by the registered seed.

**Unchanged:** the question, the 8 services, the 8 settings, the loads, the actions, 3 blocks per run, all timings, the latency measure, the scores and the seed.

## When something fails

| What happens | What the study does |
| --- | --- |
| A run goes wrong for any reason: failed requests, a restart, a crash of a tool, a failed `kubectl`, more than 5 s missing in a collector's data | Kept with its reason. Counts as one of **3 attempts**. Repeated after the other runs, in the same session |
| 3 failed attempts | The cell is given up and named in the report |
| A run is stopped from outside, or cut off by a crash or power cut | Kept. Does not count as an attempt. Run again |
| The cluster does not answer for 5 minutes, or 3 runs in a row fail | The runner stops, so that somebody can look |
| A cell has two valid runs, for example after a copy was lost | **The earlier one counts**, the other is named |
| A machine is lost | A new one continues with that part. Its runs so far were copied every 5 minutes. The report names both |
| A service has two D runs on one machine | The analysis refuses |

The runner decides all this without looking at latency. **Nothing is ever deleted or overwritten:** every failed run keeps its folder, a journal per part logs every start, attempt and stop, and each start writes its own environment and warm-up file.

Every run stores which machine it ran on and fingerprints of `PREREG.md`, this file, `loads.json` and the runner. The analysis refuses runs made with other rules, loads or timings, and shows nothing before all 88 runs are done or given up. The switch `--unfinished` overrides this for testing and prints "NOT A RESULT" first. Using it on study runs before the end must be reported.

## Every change from the registration

| Topic | Registered | Now | Makes a positive result |
| --- | --- | --- | --- |
| H1, test | t-test on 8 averages | Banerjee, both halves at 0.05 | Harder with the same runs |
| H1, runs | 2 per service | 4 per service | **Easier** |
| H2 | Tested | Exploratory | One claim fewer |
| H3 | Tested, 5-point margin | Exploratory | One claim fewer |
| Outcomes | Holds or fails | Holds, contradicted (0.025 per half), inconclusive | No change |
| Runs | 72 | 88 | see H1 |
| Machines | One | Four, balanced | No change expected |
| Reach of the claim | Not stated | The machines used, unless the check per machine holds too | Harder to overstate |
| Order of actions in the D setting | Random in every run | Runs 2 and 4 reverse runs 1 and 3 | No change expected |
| Order of runs | One random order | One per machine | No change expected |
| Warm-up | None | 10 min for all services per start, 60 s for the victim before each run. If it fails, the run is invalid | No change expected |
| Failed runs | Repeated without limit | At most 3 attempts | No change |
| Errors of the runner itself | Not covered | Count as failed attempts | No change |
| Gaps in the collected data | Not covered | A gap of more than 5 s makes a run invalid. The 132 earlier runs on AWS had none above 1.01 s | No change |
| Two valid runs of a cell | Not covered | The earlier counts | No change |
| Missing data | Not covered | At least 3 D runs per service and 7 services | Harder |
| Size, single services, randomisation, intervals | Not covered | Reported as above | No effect |
| Halving | Reported | Decides whether claims may go beyond freezing | Harder |
| Victim's own CPU limit | Used by the scores | Also reported per action | No effect |

The section "What each result means" in `PREREG.md` is replaced by:

| Result | What we may say |
| --- | --- |
| **H1 holds** | For small health-check requests to these eight services, the better pod to freeze differed between p99 and mean latency, on average. Then: how far it reaches (machines), in how many services, how large |
| **H1 contradicted** | The opposite was shown for that half. The pilot's pattern does not carry over. Publish as a note, do not go on to Sock Shop |
| **H1 inconclusive** | The study could not tell. Publish as a note, do not go on to Sock Shop |
| **H2, H3** | Numbers only |

Never "user latency", "production", "other services" or "eBPF is not needed".

## The chance to confirm H1

These replace the power figures in `PREREG.md`. The ranges cover three assumptions about noise: as in the gate runs, as in the pilot, and as in the pilot with all of it between runs. The effect with spread requests is still unknown.

| True effect, compared with the pilot | H1 holds | Also per machine | H1 holds, 3 D runs lost | Services *shown* / same direction | 75% threshold met |
| --- | --- | --- | --- | --- | --- |
| Same | 100% | 99-100% | 100% | 5 to 6 / 7 | 95-98% |
| Three quarters | 96-100% | 94-100% | | 3 to 5 / 6 | 76-84% |
| Half | 75-93% | 70-91% | 68-89% | 2 to 3 / 5 | 38-43% |
| A quarter | 31-50% | 27-47% | | 1 to 2 / 4 | 8-9% |

These figures assume that machines do not differ. At a quarter of the effect, H1 comes out as contradicted in 2-5% of studies: the services vary, and the average of the eight drawn is then sometimes really below 0.

Size is harder to show. With the pilot's full effect, the p99 half is shown to be larger than 10% in 97-100% of studies, the mean half in 79-89%.

## What the results will not cover

| | The study covers | It does not cover |
| --- | --- | --- |
| Services | These eight, from one demo application | Other services: they are not a random sample |
| Machines | The four `c6i.2xlarge` used, or this type if the check per machine holds too | Other node types or kernels |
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

If H1 does not hold, no new positive claim is left. Whether two simple scores can pick the right pod, and whether eBPF is needed for it, stay open whatever this study shows.

## Time and cost

Measured on AWS with the final code: 499 s from one run to the next, 10 min of warm-up, and about 5 min from launch to a machine that is ready.

| | Hours | Cost at $0.34/h |
| --- | --- | --- |
| 88 runs of 499 s | 12.2 | $4.15 |
| Launch, set-up and 10 min warm-up, four times | 1.0 | $0.34 |
| Allowance: 1 run in 10 repeated | 1.2 | $0.41 |
| **Total** | **14.4** | **about $5**, with disks and addresses |

Each machine needs about 3.3 h, or 3.6 h with repeats. The registration said 9 h and $3-4, draft 2 said 11.5 h and $4-5.

## Checks

| Check | Result |
| --- | --- |
| `analysis/action.py --selftest`: the method worked out by hand, printed t values, every rule above, on made-up studies | 40 of 40 |
| [validation.txt](validation-draft-3.txt), from `validate_amendment.py`: all percentages above, through the study's own `decide()` | see there |
| [recovery.txt](../recovery.txt), from `recovery_test.py`: the real runner on a real cluster while things break: signals, a hard kill, a cut-off label, `kubectl` failing and hanging, a tool that does not start, a restarting container, a full disk, two runners at once, a lost machine | 17 of 17 on AWS and in a local VM |
| One complete study run by the final code on AWS, through the real `run 1` with a copy of this file marked as in force | Valid, 17 readings, no failed request, 499 s from its start to the next run's. The analysis found nothing wrong with it and refused to show a result, because the other runs were missing |
| The gate results, computed again with the new analysis | Unchanged |

The recovery test found three more bugs, all fixed: after a hard kill the collectors kept running and would have disturbed the next run; a full disk could leave a hole in the data of a run called valid; and the analysis crashed on very short runs and on broken data lines, instead of refusing the first and skipping the second. The losing of a machine is imitated by giving the runner another machine name; everything else is real.

**Test runs with data on H1.** The recovery tests ran short versions of the D setting for payment and ad, in the local VM and on one AWS machine, and the complete run was one study cell (product catalogue, D setting, run 2). We looked only at validity, order, counts and durations. The AWS machine was terminated with its runs on it, and none of these runs can enter the study.

## Code

| File | Change since draft 2 |
| --- | --- |
| `analysis/action.py` | Banerjee's interval, two thresholds, check per machine, H2 exploratory, duplicates, refusal of irregular runs |
| `analysis/culprit.py` | Skips data lines broken by a full disk. The pilot's results are unchanged |
| `scripts/run_action.py` | Four parts, failure handling, journal, machine identity, `rehearse` for tests |
| `scripts/aws/run_action.sh`, `scripts/aws/cluster.sh` | `run 1` to `run 4`; `mirror` copies results every 5 minutes, `push` brings rules and finished runs to a new machine |
| `results-aws-action/validate_amendment.py`, `recovery_test.py` | The checks above |
| `results-aws-action/history/` | Drafts 1 and 2 with their results, and draft 2's code, so that its figures can still be reproduced |
