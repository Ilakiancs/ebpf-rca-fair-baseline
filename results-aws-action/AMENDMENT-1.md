# Amendment 1 to the action study

**Status: final text for approval, 2026-12-24, NOT in force.** It takes effect only when the author approves it and this line is changed to begin with "Status: in force". Until then the runner refuses to start study runs.

**The method is frozen.** Before approval it changes only if a concrete fault in its validity is found, and that change would be listed here.

The registration, [PREREG.md](PREREG.md) (commit `a24b491`), stays as it was. Where the two differ, this file counts.

**No study run exists.** What had been seen is what `PREREG.md` lists: the pilot, the gate runs, which measure no latency while a single pod is acted on, and short test runs of the code. The test runs for this amendment are listed under
[Checks](#checks). Nobody looked at their latencies.

## In short

| | Registered | Now |
| --- | --- | --- |
| **H1**, the best pod to act on flips with the goal | t-test on 8 averages, 2 runs per service | **Two tests that must agree**, on 4 runs per service: Banerjee's method (1960) and a t-test on the four machine averages. The only hypothesis that is tested |
| **H2**, matching the score to the goal helps | Tested after H1 | Exploratory |
| **H3**, eBPF is not needed | Tested after H2 | Exploratory |
| **Runs** | 72 on one machine | **88 on four machines**, each service once per machine in the D setting. **All 32 D runs are needed** to decide H1 |

## What must be disclosed

1. **The test of H1 was changed after registration, before any study run.** The registered t-test can accept "on average over these eight services" falsely in up to 25% of studies when one service differs and is also noisy ([COMMON-MEAN.md](COMMON-MEAN.md)). An independent AI-assisted review found this. The assistant had
   first defended the test with a wrong argument ([REVIEW.md](REVIEW.md), section 1).
2. **Two more runs per service raise the chance of confirming H1.** This comes from more measurement, not from a weaker test, and was decided without study data.
3. **The registered power of H2 was wrong:** about 2% at best, not "about 0.87 or more". H2 has the same fault as H1's old test. Our design cannot repair it: seven of its eight settings are run once per service, so the noise of a service cannot be estimated there as Banerjee's method needs. A design with repeated runs in every setting could test it.
4. **H3 is no longer tested.** This study can **not** support the claim that eBPF is unnecessary.
5. **Two safeguards were added after draft 3**, again from the independent AI-assisted review and again before any study data: both tests must confirm H1, and all 32 D runs must be there. Both make it harder to confirm H1.
6. The AI assistant that designed the study also wrote the code, the simulations and this text. The independent review was AI-assisted too. **No statistician has checked the method.**

### Earlier versions, all before any study data

| Version | H1 | H2 | H3 | Why it was replaced |
| --- | --- | --- | --- | --- |
| Registered | t-test | Tested, wrong power figure | Tested on the average of p99 and mean | Audit |
| Audit ([AUDIT.md](AUDIT.md)) | t-test | Tested with Holm | Each goal on its own, "agreement rule" | The rule punished harmless disagreement |
| [Draft 1](history/AMENDMENT-1-draft-1.md) | t-test | Tested with Holm | "Bad run" rule | No published basis, failed on new cases |
| [Draft 2](history/AMENDMENT-1-draft-2.md) | t-test | Tested after H1 | Exploratory | H1's and H2's test was not valid for the claim |
| [Draft 3](history/AMENDMENT-1-draft-3.md) | Banerjee, 4 runs on 4 machines | Exploratory | Exploratory | If a machine moves all services alike, Banerjee alone errs too often |
| **Final** | Banerjee and machine averages, all 32 D runs | Exploratory | Exploratory | |

## The test of H1

For each service and D-setting run, the value is the log ratio of latency between freezing one pod and freezing the other, averaged over the run's three blocks. It is positive if H1 is right. H1 has two halves: p99 (freezing the burst pod is better) and mean (freezing the short-slice pod is better).

**H1 is decided only with the complete matrix: 8 services × 4 machines, one valid run each, 32 in all.** Otherwise see [Without all 32 runs](#without-all-32-runs).

**Both of these tests must confirm both halves.** They start from the same average and differ in what they take as its uncertainty:

| | Test 1: Banerjee | Test 2: machine averages |
| --- | --- | --- |
| **Uncertainty from** | The four runs of each service | The four machines, each averaged over all eight services |
| **Assumes** | All runs are independent; the runs of a service are normally distributed around its own effect | The four machine averages are independent of each other and normally distributed around the same effect, with the same spread |
| **Right even if** | Services differ in effect and in noise | The runs of a machine have anything in common |
| **Can go wrong if** | A machine moves all its runs alike | The machine averages are far from normally distributed, which four values cannot show |
| **Critical value** | Student's t, 3 degrees of freedom, per service | Student's t, 3 degrees of freedom |

**Test 1.** For service *i* with nᵢ = 4 runs, average x̄ᵢ and variance sᵢ², the interval for the average over the eight services is

> mean(x̄ᵢ) ± (1/8) · √( Σ tᵢ² sᵢ² / nᵢ ), with tᵢ from Student's t with nᵢ − 1 degrees of freedom.

**Test 2.** An ordinary t interval on the four machine averages.

Test 1 is equation 10 of [Banerjee (1960)](https://dspace.isical.ac.in/items/466c5e61-19d1-454c-9f72-733591165967) with all cᵢ = 1/8, unchanged. Compared with the scan of the paper, line by line:

| | Paper | Code (`interval()` in `analysis/action.py`) |
| --- | --- | --- |
| Degrees of freedom | nᵢ − 1 for each group on its own, never pooled | The same: 3 |
| Critical value | Two-sided: the interval covers the truth with at least the chosen probability | 90% interval: t = 2.353. 95% interval: 3.182 |
| Guarantee | For any means and any variances, normal values, independent samples | Simulated worst case 5.1% per side under the same assumptions, within simulation error of 5% |
| One side only | Not in the paper | Follows from symmetry: the error is split equally, so each side of the 90% interval errs in at most 5%, under the paper's assumptions |

### Two thresholds, for two different statements

| Outcome | Rule, for **both tests** | Level | Why |
| --- | --- | --- | --- |
| **Holds** | **Both** halves: the lower end of the **90%** interval is above 0 | 0.05 per half | All must pass, so no correction: H1 is false if either half is, and that half passes in at most 5%, if the assumptions of at least one of the two tests are met |
| **Contradicted** | **The same** half, p99 or mean, in both tests: the upper end of the **95%** interval is below 0 | 0.025 per half | One half is enough, so two chances to err: 2 × 0.025 = 0.05 (Bonferroni) |
| **Inconclusive** | Anything else. **Also whenever the two tests disagree about a half that the outcome depends on** | | Never "there is no difference" |

- **If the tests disagree,** the report says so and shows both estimates with both intervals.
- **"Contradicted" needs both tests to reverse the same latency goal.** If one test reverses p99 and the other only the mean, H1 is inconclusive. A machine that moves all services alike can fake a reversal just as it can fake an effect.
- **The error rates are conditional.** "Holds" and "contradicted" are each false in at most 5% of studies **if the assumptions of at least one of the two tests are met**, because both must agree. At an effect of exactly 0 either would be wrong; together at most 7.5% under the same condition, and 6.8% in the worst case simulated. If both sets of assumptions fail, for example with machine averages far from normal *and* runs that depend on each other, no error rate is guaranteed. Four values per service and four machines are too few to check normality.

### Without all 32 runs

If even one D run is missing for good, or is not on its own machine, **H1 is "not evaluated"**: no test or p-value for H1, no "holds", "contradicted" or "inconclusive", no statement on the 75% threshold or on halving. In its place the report gives, under the heading "Estimates only":

- which runs are missing, and why each attempt failed,
- the average of each half over the services with 3 or 4 runs, with Banerjee's 90% interval as a description,
- the machine averages over the services that ran on all four machines,
- the values of every single service, and H2 and H3 as planned.

The paper then says: **"H1 was not tested, because the data are incomplete."** Missing runs are never filled in, and none are added after a result has been seen. With 3 attempts per run, this happens in about 0.4% of studies if 1 attempt in 20 fails, and in 3% if 1 in 10 fails.

**What the claim covers.** H1 is about the average over **these eight services**. It is not tied to a single machine, because the differences between the four machines are part of the test.

## Are the runs independent?

Banerjee's proof needs independent runs. This is where the design had to change.

**Why one test is not enough.** The independent AI-assisted review simulated the four-machine design: true average 0 in the p99 half, one odd service, and a machine that moves all its runs alike. Rebuilt here from its description, with 500,000 studies per figure:

| H1 falsely confirmed, by correlation between the runs of a machine | Banerjee alone | Machine averages | **Both required** |
| --- | --- | --- | --- |
| 0, review / here | 1.36% / 1.34% | 4.99% / 4.97% | **0.99% / 0.97%** |
| 0.25 | 8.69% / 8.60% | 4.99% / 4.97% | **3.81% / 3.80%** |
| 0.5 | 14.68% / 14.72% | 4.95% / 4.99% | **4.66% / 4.70%** |

The figures agree within simulation error. In this simulation, where all noise is normal, the machine averages alone keep 5% as well. Banerjee is required on top because it uses the spread of every single service, and the averages rest on only four values.

**Why four machines and not two.** With two, each service would run twice on each machine. If a machine makes those two runs alike, four runs are worth less than four, and Banerjee errs in 7% at correlation 0.5 in the simulated case ([draft 3](history/AMENDMENT-1-draft-3.md)). With four machines no service is repeated on a machine.

**Why the correlation should be small.** Each value compares two actions taken within minutes in the same run, so anything that slows both equally cancels. This is an argument, not a measurement: the pilot used one machine, so nothing here can tell how much machines differ.

**Within a machine, over time.**

| Threat | Protection | False "holds" with both tests, simulated with normal noise (5% allowed) |
| --- | --- | --- |
| Steady drift within a run, latency falling by 43% | Actions in random order; runs 2 and 4 are runs 1 and 3 backwards | 0.5% |
| The same drop, early in the run | 10 min and 60 s warm-up | 0.3% |
| 5, 10 or 20% of an action left in the next reading | 4 s of normal load between actions, random order | 1.2% at most; it shifts the average by at most 0.005 |
| A machine state shared by all services, gone after about 1 run, half of all noise | Order of runs drawn for each machine | 1.2% |
| The same, lasting about 3 runs | Machine averages | 2.8% |
| The same, lasting about 10 runs | Machine averages | 4.2% (Banerjee alone: 9.7%) |

43% is what payment's p99 lost during one gate run, the largest drift we have seen. The rows on drift and carry-over use the study's real order of actions.

**What the pilot says about time:** in its 16 D runs on one machine over four hours, a run was not like the one before it (correlation −0.10 for p99, −0.13 for the mean; chance alone gives about −0.5 to +0.3). It shows no trend, but 16 runs would only reveal a strong one. The study reports the correlation with time as well.

**A flaw in draft 2, fixed:** both machines used the same shuffle, so the runs of a service came at related times on each. The order is now drawn for each machine.

## Reported next to H1, without any effect on the outcome

- **The random order alone:** a randomisation test. Exact if the two actions never differ in any block.
- **The registered t-test.** A small p only means "not all of the eight effects are zero or negative".
- **Size:** whether Banerjee's 90% interval shows the effect to be larger than, smaller than or unclear against **10%**, with 5% and 15% next to it. 10% is a judgement, see [REVIEW.md](REVIEW.md), section 4.
- **Single services:** from its own four runs, each service is *shown* (both halves above 0, t-test at 0.05), *same direction*, or *no*. The count is always given, and whether it meets the **predefined 75% threshold** (6 of 8). Below it, the effect is called "true on average, but not consistent across services".
- **Halving:** conclusions speak of *freezing* a pod. They may speak of *acting on* a pod only if halving its CPU gives both halves of H1 too, by the same two tests.
- **The victim's own CPU limit:** how long it stopped the victim, per action. Nothing is left out because of it.

## Exploratory: H2 and H3

Averages over the services and the value of every service. **No interval, no p-value, no pass or fail**, because this design runs seven of the eight settings once per service. It gives no estimate of a service's noise in those settings, which the method used for H1 needs. Other designs could test both.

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
| 3 failed attempts | The run is given up and named in the report. If it is a D run, H1 is not evaluated |
| A run is stopped from outside, or cut off by a crash or power cut | Kept. Does not count as an attempt. Run again |
| The cluster does not answer for 5 minutes, or 3 runs in a row fail | The runner stops, so that somebody can look |
| A cell has two valid runs, for example after a copy was lost | **The earlier one counts**, the other is named |
| A machine is lost | **Its part starts again from the first run on a new machine**, because the matrix needs all eight services from the same one. The runs of the lost machine are kept and named, but do not count. It cannot come back |
| A service has two D runs on one machine | The analysis refuses |

A machine may be replaced only if it can no longer be reached or started. A failed or surprising run is no reason. The reason is written down before the new machine starts, and reported.

The runner decides all this without looking at latency. **Nothing is ever deleted or overwritten:** every failed run keeps its folder, a journal per part logs every start, attempt and stop, and each start writes its own environment and warm-up file.

Every run stores which machine it ran on and fingerprints of `PREREG.md`, this file, `loads.json` and the runner. The analysis refuses runs made with other rules, loads or timings, and shows nothing before all 88 runs are done or given up. The switch `--unfinished` overrides this for testing and prints "NOT A RESULT" first. Using it on study runs before the end must be reported.

## Every change from the registration

| Topic | Registered | Now | Makes a positive result |
| --- | --- | --- | --- |
| H1, test | t-test on 8 averages | Banerjee **and** machine averages, both halves at 0.05 | Harder with the same runs |
| H1, runs | 2 per service | 4 per service | **Easier** |
| H2 | Tested | Exploratory | One claim fewer |
| H3 | Tested, 5-point margin | Exploratory | One claim fewer |
| Outcomes | Holds or fails | Holds, contradicted (0.025 per half), inconclusive, not evaluated | No change |
| Runs | 72 | 88 | see H1 |
| Machines | One | Four, balanced | No change expected |
| Reach of the claim | Not stated | These eight services; differences between machines are part of the test | Harder to overstate |
| Lost machine | The study resumes on a new one | The part starts again on a new one | No change |
| Order of actions in the D setting | Random in every run | Runs 2 and 4 reverse runs 1 and 3 | No change expected |
| Order of runs | One random order | One per machine | No change expected |
| Warm-up | None | 10 min for all services per start, 60 s for the victim before each run. If it fails, the run is invalid | No change expected |
| Failed runs | Repeated without limit | At most 3 attempts | No change |
| Errors of the runner itself | Not covered | Count as failed attempts | No change |
| Gaps in the collected data | Not covered | A gap of more than 5 s makes a run invalid. The 132 earlier runs on AWS had none above 1.01 s | No change |
| Two valid runs of a cell | Not covered | The earlier counts | No change |
| Missing data | Not covered | Any missing D run: H1 is not evaluated, estimates only | Harder |
| Size, single services, randomisation, intervals | Not covered | Reported as above | No effect |
| Halving | Reported | Decides whether claims may go beyond freezing | Harder |
| Victim's own CPU limit | Used by the scores | Also reported per action | No effect |

The section "What each result means" in `PREREG.md` is replaced by:

| Result | What we may say |
| --- | --- |
| **H1 holds** | For small health-check requests to these eight services, the better pod to freeze differed between p99 and mean latency, on average. Then: in how many services, how large |
| **H1 contradicted** | The opposite was shown for that half. The pilot's pattern does not carry over. Publish as a note, do not go on to Sock Shop |
| **H1 inconclusive** | The study could not tell, and whether the two tests disagreed. Publish as a note, do not go on to Sock Shop |
| **H1 not evaluated** | H1 was not tested, because the data are incomplete. Estimates only. Publish as a note, do not go on to Sock Shop |
| **H2, H3** | Numbers only |

Never "user latency", "production", "other services" or "eBPF is not needed".

## The chance to confirm H1

These replace the power figures in `PREREG.md`. **Both tests must confirm both halves.** The ranges cover three assumptions about noise: as in the gate runs, as in the pilot, and as in the pilot with all of it between runs. The correlation is the share of the noise that a machine gives to all its runs alike.

| True effect, compared with the pilot | Correlation 0 | 0.1 | 0.25 | 0.5 |
| --- | --- | --- | --- | --- |
| Same | 100% | 98-100% | 93-100% | 83-99% |
| Three quarters | 94-99% | 89-99% | 77-96% | 63-92% |
| Half | 71-91% | 61-85% | 48-79% | 33-65% |
| A quarter | 25-50% | 20-40% | 14-33% | 10-25% |

- **The price of the second test** is small if machines are alike: at half the effect 71-91% instead of 76-93%. If machines differ, it is large, and it should be: Banerjee alone would then claim too much.
- **Which column applies is not known.** The pilot used one machine. The study itself will show how much its four machines differ.
- **"Contradicted"** comes out in 2-5% of studies at a quarter of the effect. The services vary, and the average of the eight drawn is then sometimes really below 0.

| True effect | Services *shown* / same direction | 75% threshold met | p99 shown to be larger than 10% | Mean |
| --- | --- | --- | --- | --- |
| Same | 5 to 6 / 7 | 96-97% | 97-100% | 78-89% |
| Three quarters | 3 to 5 / 6 | 76-83% | 80-98% | 38-54% |
| Half | 2 to 3 / 5 | 36-43% | 40-76% | 7-13% |
| A quarter | 1 to 2 / 4 | 7-9% | 9-25% | 1% |

This second table assumes that machines do not differ.

## What the results will not cover

| | The study covers | It does not cover |
| --- | --- | --- |
| Services | These eight, from one demo application | Other services: they are not a random sample |
| Machines | `c6i.2xlarge`, judged from four of them | Other node types or kernels |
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

**All hours and costs below are estimates.** They rest on one full-length run and the gate runs, measured on AWS with the code of draft 3: 499 s from one run to the next, 10 min of warm-up, and about 5 min from launch to a machine that is ready.

| Estimate | Hours | Cost at $0.34/h |
| --- | --- | --- |
| 88 runs of 499 s | 12.2 | $4.15 |
| Launch, set-up and 10 min warm-up, four times | 1.0 | $0.34 |
| Allowance: 1 run in 10 repeated | 1.2 | $0.41 |
| **Total** | **14.4** | **about $5**, with disks and addresses |

Each machine should need about 3.3 h, or 3.6 h with repeats. **Replacing a lost machine** is estimated to add the hours it had run plus a new set-up: up to roughly 4 h and $1.40 per loss. No machine has been lost so far, so this has not been measured, and more failed runs or a second loss would add more. The registration said 9 h and $3-4, draft 2 said 11.5 h and $4-5.

## Checks

| Check | Result |
| --- | --- |
| `analysis/action.py --selftest`: the method worked out by hand, printed t values, every rule above, on made-up studies | 46 of 46 |
| [validation.txt](validation.txt), from `validate_amendment.py`: all percentages above, through the study's own `decide()` | see there |
| [recovery.txt](recovery.txt), from `recovery_test.py`: the real runner on a real cluster while things break: signals, a hard kill, a cut-off label, `kubectl` failing and hanging, a tool that does not start, a restarting container, a full disk, two runners at once, a lost machine | 17 of 17 with the frozen code in a local VM. 17 of 17 with draft 3's code on AWS; since then only the handling of a lost machine changed |
| One complete study run on AWS with the code of draft 3, through the real `run 1` with a copy of this file marked as in force | Valid, 17 readings, no failed request, 499 s from its start to the next run's. The analysis found nothing wrong with it and refused to show a result, because the other runs were missing |
| The gate results, computed again with the new analysis | Unchanged |

The recovery test found three more bugs, all fixed: after a hard kill the collectors kept running and would have disturbed the next run; a full disk could leave a hole in the data of a run called valid; and the analysis crashed on very short runs and on broken data lines, instead of refusing the first and skipping the second. The losing of a machine is imitated by giving the runner another machine name; everything else is real.

**Test runs with data on H1.** The recovery tests ran short versions of the D setting for payment and ad, in the local VM and on one AWS machine, and the complete run was one study cell (product catalogue, D setting, run 2). We looked only at validity, order, counts and durations. No AWS machine was started for the two safeguards. The earlier AWS machine was terminated with its runs on it, and none of these runs can enter the study.

## Code

| File | Change since draft 2, with **the two safeguards** |
| --- | --- |
| `analysis/action.py` | Banerjee's interval, two thresholds, **both tests must agree, no decision without all 32 D runs, one machine per part**, H2 exploratory, duplicates, refusal of irregular runs |
| `analysis/culprit.py` | Skips data lines broken by a full disk. The pilot's results are unchanged |
| `scripts/run_action.py` | Four parts, failure handling, journal, machine identity, `rehearse` for tests, **a part starts again on a new machine** |
| `scripts/aws/run_action.sh`, `scripts/aws/cluster.sh` | `run 1` to `run 4`; `mirror` copies results every 5 minutes, `push` brings rules and records to a new machine |
| `results-aws-action/validate_amendment.py`, `recovery_test.py` | The checks above |
| `results-aws-action/history/` | Drafts 1 to 3 with their results, and draft 2's code. Draft 3's code is commit `43de69c` |
