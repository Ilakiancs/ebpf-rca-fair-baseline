# Which pod should you act on? Results

Plan: [PREREG.md](PREREG.md), changed by [AMENDMENT-1.md](AMENDMENT-1.md) before the first run (in force since commit `932a14d`). The complete output of the registered analysis is in [analysis-output.txt](analysis-output.txt). Reproduce it with:

```bash
python3 analysis/action.py results-aws-action
```

and the figure with:

```bash
python3 analysis/action_figure.py results-aws-action results-aws-action/h1.svg
```

## Verdict: H1 is contradicted

**The question.** Two pods slow a third one down. Does the best pod to act on depend on whether you care about p99 or mean latency?

**H1 said yes:** in the pilot's main setting, freezing the burst pod gives lower p99, **and** freezing the short-slice pod gives lower mean latency. Both halves had to hold.

**The study shows the opposite for the mean half.** Freezing the burst pod gave lower p99 and lower mean latency, on average, for each of the eight services. Of the 32 single runs, 31 point that way for p99 and 32 for the mean. The pilot's pattern does not carry over.

![Latency with the short-slice pod frozen divided by latency with the burst pod frozen, for each service](h1.svg)

| Half of H1 | Value per run, positive if H1 is right | Average | 90% interval, Banerjee | 90% interval, machine averages | Both tests |
| --- | --- | --- | --- | --- | --- |
| p99: freezing burst is better | log(short-slice pod frozen ÷ burst pod frozen) | +1.50 | +1.42 to +1.58 | +1.33 to +1.67 | As predicted |
| Mean: freezing short is better | log(burst pod frozen ÷ short-slice pod frozen) | **−0.50** | −0.54 to −0.46 | −0.59 to −0.41 | **The reverse** |

**The two halves have opposite signs on purpose,** so that a positive value always agrees with H1. The figure divides the same way round in both panels.

**"The reverse" has a stricter rule:** in both tests the upper end of the 95% interval must be below 0. For the mean half it is −0.45 (Banerjee) and −0.38 (machine averages).

**As ratios of geometric mean latency:** with the short-slice pod frozen, p99 was 4.5 times and mean latency 1.65 times as high as with the burst pod frozen.

**Following the registered rule, the work on H1 stops here.** No repeat on Sock Shop, no further runs, no new analysis to rescue it.

## What this means

- **We may say:** for small health-check requests to these eight services, next to these two synthetic pods, the same pod was the better one to freeze for both goals, on average.
- **We may no longer say** that the pilot suggests the best pod changes with the goal. That was found after the fact on four services, and it did not survive the test.
- **The author expected this.** A prediction registered under embargo before the first run said that H1 would fail. By its own rules it does not count, [see below](#a-prediction-under-embargo).
- **No new positive claim is left.** The amendment said so in advance for this case.
- **Why the pilot looked different is not known.** The study sent its requests spread out, the pilot in groups of eight ([correction](../results-aws-culprit/RESULTS.md)). It also used more services, more machines and three readings per action instead of one. It was not built to tell which of these matters.

## Setup as run

| | |
| --- | --- |
| Runs | 88 of 88 valid at the first attempt. None repeated, given up or left out |
| Machines | Four new `c6i.2xlarge`, one after the other, 22 runs each. Kernel 7.0.0-1021-aws and a time slice of 2.8 ms on all four, recorded once at the start of each part ([1](environment-1-20261225-190327.txt), [2](environment-2-20261226-013714.txt), [3](environment-3-20261226-045824.txt), [4](environment-4-20261226-081920.txt)) |
| Time | First machine session from 2026-12-25 19:03 UTC, starting with a warm-up of ten minutes. **First measured run from 19:13 UTC.** Last session ended 2026-12-26 11:32 UTC |
| Requests | 2,775,168 while the pods were acted on or left alone. None failed |
| Loads | CPU use of the short-slice pod between 1.7% below and 2.2% above its target, in every run |
| Cost of the collectors | eBPF probe 0.70%, `/proc` sampler 1.05% of one CPU on average |

## Reported next to H1

None of this affects the verdict.

| | p99 half | Mean half |
| --- | --- | --- |
| Single machines | +1.31, +1.60, +1.63, +1.45 | −0.39, −0.55, −0.56, −0.51 |
| Services, lowest to highest | +0.55 to +1.98 | −0.63 to −0.24 |
| Average without any one service | +1.43 to +1.63 | −0.54 to −0.48 |
| Size | Larger than 15% | Larger than 15%, in the reverse direction |
| Random order alone, p | 0.0001 | 0.5 or more |
| Registered t-test, p | Below 0.0001 | 0.5 or more |
| Correlation with time since the machine started | −0.18 | +0.03 |

**Consistency.** H1 was shown in 0 of 8 services, and none had both halves in the predicted direction. The predefined threshold was 6 of 8.

**Halving the CPU instead of freezing** was a secondary check without a verdict of its own. It gave the same directions with smaller effects: p99 half +0.11, mean half −0.21. By the registered rule, claims may speak of freezing a pod only.

**The victims' own CPU limits** stopped them for at most 1.9 ms per second, averaged over the runs of a service with the same action (currency, burst pod frozen), and for at most 3.4 ms per second in a single run. This says how long, not what it did to latency. The averages are in [analysis-output.txt](analysis-output.txt).

**Latency in the main setting,** geometric means over the 32 runs, in ms:

| Action | p99 | Mean |
| --- | --- | --- |
| Nothing | 3.82 | 0.60 |
| Freeze the burst pod | **0.80** | **0.34** |
| Freeze the short-slice pod | 3.58 | 0.56 |
| Halve the burst pod | 3.31 | 0.48 |
| Halve the short-slice pod | 3.71 | 0.59 |

## Exploratory: H2 and H3

Numbers only. The design cannot test either. Every setting counts the same, although the main setting has four runs per service and the others one.

**H2, matching the score to the goal.** Difference in latency removed, in percentage points, averaged over the eight services:

| Goal | Matched score minus the other | Matching helped in |
| --- | --- | --- |
| Mean: `share` minus `slices` | −10.6 | 0 of 8 services |
| p99: `slices` minus `share` | +30.4 | 8 of 8 services |

**H3, scores without eBPF against scores with it:**

| Goal | Without minus with eBPF | Services, lowest to highest | Named different pods in |
| --- | --- | --- | --- |
| p99: `slices` minus E2 | −9.2 points | −29.7 to +13.6 | 14 of 88 runs |
| Mean: `share` minus E1 | −8.9 points | −13.4 to −5.0 | 42 of 88 runs |

Where they differed, single runs ranged from −88.3 to +56.3 points at p99 and from −55.4 to −4.4 on the mean. On average, the eBPF scores removed more latency for both goals.

**The value of every service,** in percentage points. In brackets: runs, out of 11, in which the two scores named different pods.

| Service | H2, mean: `share` minus `slices` | H2, p99: `slices` minus `share` | H3, p99: `slices` minus E2 | H3, mean: `share` minus E1 |
| --- | --- | --- | --- | --- |
| ad | −13.0 | +35.7 | −11.0 (1) | −13.4 (6) |
| cart | −17.3 | +47.5 | +13.6 (2) | −10.6 (5) |
| checkout | −10.6 | +22.8 | −29.7 (4) | −10.6 (5) |
| currency | −7.6 | +24.9 | 0.0 (0) | −5.0 (5) |
| payment | −6.5 | +30.9 | 0.0 (0) | −5.4 (5) |
| productcatalog | −10.3 | +22.2 | −23.0 (3) | −10.3 (5) |
| recommendation | −6.1 | +27.4 | −4.1 (1) | −5.4 (6) |
| shipping | −13.3 | +32.2 | −19.4 (3) | −10.1 (5) |

Amendment 1 asks for these values. The registered program prints them for H2, but for H3 only the lowest and the highest. The H3 values come from the same unchanged function of that program:

```bash
python3 -c "import sys; sys.path.insert(0, 'analysis'); import action as a; t = a.table(a.load('results-aws-action')[0]); [print(g, v, format(100 * x, '+.1f')) for g in a.GOALS for v, x in a.without_ebpf(t, g)['v'].items()]"
```

**All scores, all 88 runs:**

| Score | Named burst | Named short | p99 removed | Named the better pod, p99 | Mean removed | Named the better pod, mean |
| --- | --- | --- | --- | --- | --- | --- |
| `share` | 16 | 72 | 24.8% | 17 | 24.5% | 25 |
| `slices` | 70 | 18 | 55.2% | 69 | 35.1% | 75 |
| E1 (eBPF, all waits) | 58 | 30 | 45.7% | 57 | 33.4% | 67 |
| E2 (eBPF, waits over 1 ms) | 80 | 8 | **64.4%** | 79 | **37.0%** | 81 |
| N1 (plain CPU use) | 16 | 72 | 24.8% | 17 | 24.5% | 25 |

**What to compare these counts with** (worked out after the result was known): in this mix of runs, always naming the burst pod would have picked the better pod in 87 of 88 runs at p99 and in 79 on the mean. So a high count here is no proof that a score is good. The mix rarely offers a case where the other pod is better.

**A check that only asks "did acting on it help?"** accepted both pods in 55 of 88 runs at p99 and in 67 on the mean. If the gain must exceed the noise, in 50 and 56.

The registered regret, p95, the counts for halving, latency removed by pairs of scores and the CPU lost by halving are in [analysis-output.txt](analysis-output.txt).

### The eight settings

Runs in which freezing the **burst** pod was better:

| Burst pod off for | Slice, short-slice pod | CPU, short-slice pod | p99 | Mean |
| --- | --- | --- | --- | --- |
| **15 ms** | **0.2 ms** | **0.32** (main setting) | 31 of 32 | 32 of 32 |
| 15 ms | 0.2 ms | 0.20 | 8 of 8 | 8 of 8 |
| 15 ms | 1 ms | 0.32 | 8 of 8 | 8 of 8 |
| 15 ms | 1 ms | 0.20 | 8 of 8 | 8 of 8 |
| 35 ms | 0.2 ms | 0.32 | 8 of 8 | 7 of 8 |
| 35 ms | 0.2 ms | 0.20 | 8 of 8 | 8 of 8 |
| 35 ms | 1 ms | 0.32 | 8 of 8 | **1 of 8** |
| 35 ms | 1 ms | 0.20 | 8 of 8 | 7 of 8 |

**One setting looks like H1, and it does not save it.** With rare bursts, 1 ms slices and the higher CPU use, freezing the short-slice pod was better for the mean in 7 of 8 runs, by about 5% on average. H1 was about the main setting only. This setting stands out only after looking at eight, and each service ran there once.

## What changed between the registration and the first run

Amendment 1 lists this in full under ["What must be disclosed"](AMENDMENT-1.md#what-must-be-disclosed). In short:

- **The test of H1 was replaced.** The registered t-test could accept "on average over these eight services" falsely in up to 25% of studies if one service differs and is also noisy. An AI-assisted review found this, after the assistant had first defended the test with a wrong argument.
- **Four runs per service instead of two** raise the chance of confirming H1. This comes from more measurement, and was decided without study data.
- **The registered power of H2 was wrong:** about 2% at best, not "about 0.87 or more". H2 became exploratory.
- **H3 is no longer tested.** This study can not support the claim that eBPF is unnecessary.
- **Two safeguards were added:** both tests must agree, and all 32 main runs must exist. Both make it harder to confirm H1.
- **No statistician has checked the method.** The reviews were AI-assisted.

## A prediction under embargo

On 2026-12-25 at 18:50 UTC, the author registered a secondary prediction for this study on OSF ([osf.io/db97w](https://osf.io/db97w)), under embargo until 2028-12-24, so the page cannot be opened yet. That was 13 minutes before the first machine session began (19:03) and 23 minutes before the first measured run (19:13). The ten minutes from 19:03 to 19:13 were a warm-up whose requests do not count ([journal](journal-1.jsonl)). The prediction comes from a model built after the registration of H1, by the same author and AI assistant, from the same pilot and this study's [gate runs](gates.txt). **It expected H1 to fail**, with the burst pod the better one to freeze for both goals. It changed nothing in this study, and H1 was the only hypothesis tested.

**Its official status is "not evaluated".** Its rules asked for a record of the scheduler settings before the first and after the last run on each of the four machines. All eight records were omitted: the AI assistant, which ran the machines, left the step out, and the machines were gone when it was noticed. This was written down at 11:40 UTC on 26 December, before the analysis was run. The records cannot be made up afterwards. H1 does not need them.

**The hypothetical verdict without that condition is "consistent".** The rules require us to report it under this name. It is not a verdict and no support for the model.

**M3, the order of the services: "predicted order found".** This is a description that never counts towards the verdict. The rank correlation between the predicted and the measured order is +0.67, over only eight services. The order fits, but that is no proof of the model's reason for it.

**Still under embargo:** the model, its predicted numbers, the limits for each outcome, and the evaluation's figures on sizes and errors, which its rules also ask us to report. They will be published with the prediction.

**Work on a different question is being planned,** not started: when does the best pod change with the load? Nothing in this note permits it. It needs its own registration, new data, and a written decision by the author. Its predictions have to use scheduler settings that were really recorded. This study recorded the kernel version, the time slice, the CPU layout and, in each run, the CPU priority of the other pods relative to the victim, capped at 1. That does not replace the missing records. What needs more than that is on hold. No later result counts for or against H1. A critic may still see this work as going on after a failure.

## Limits

- **Services:** these eight, from one demo application, are not a random sample.
- **Machines:** one node type and one kernel, judged from four machines. One competing pair of synthetic pods, always busy, with fixed CPU patterns.
- **Latency:** small health-check requests. They measure the time to get a CPU and answer, not the latency of real requests.
- **Statistics:** "contradicted" is false in at most 5% of studies if the assumptions of at least one of the two tests are met. Four machines and four runs per service are too few to check normality.

## Deviations and disclosure

- **This study,** as governed by `PREREG.md` and Amendment 1: we know of no deviation in the runs, the scoring or the analysis.
- **The separate prediction under embargo:** all eight required scheduler records were omitted, [see above](#a-prediction-under-embargo).
- **A pause of about three hours** between machines 1 and 2, because the login to AWS had expired. Every part ran without a break on its own machine.
- **Nobody looked at latencies before all 88 runs were in.** During the study we checked only whether runs were valid. `--unfinished` was not used.
- **Made after the result was known,** as description: the ratios of geometric means, the table of latencies in ms, the counts of single runs that point one way, the largest throttling in a single run, the 5% in one of the eight settings, the counts for always naming the burst pod, the comparison with the pilot at the end, and the figure.
- **AI use:** an AI assistant (Claude) designed the study, wrote the code, ran the machines and wrote this text. The author made the decisions named in `PREREG.md`, approved the registration and the amendment, and gave the order to start. An AI-assisted review of a draft of this note asked for corrections, which we checked against the raw data before making them.

## Consequence for the paper

No number in release 1.6.1 changes. For the pilot's scenario D the paper reports that freezing the innocent pod gave a median 71% of the relief of freezing the culprit, and says that this holds for grouped requests only.

**Counted the same way, this study finds much less with spread requests:** freezing the short-slice pod gave a median −2% of the p99 relief of freezing the burst pod over all 32 main runs, and 7% for the pilot's four services. Relief is p99 with nothing frozen minus p99 with the pod frozen.

**Against doing nothing,** freezing the short-slice pod cut p99 by 5.1% and freezing the burst pod by 76.9%. Each is the average of the reductions of the 32 single runs. The table of latencies above gives about 6% and 79%, because there latency is averaged first and the reduction taken afterwards.
