# Final statistical review of the action study

2026-12-24, before any study run. Written by the AI assistant that also designed the study, so it is **not an independent review**. Numbers come from [review.txt](review.txt)
(`python3 results-aws-action/review_tests.py`) and [validation-draft-2.txt](history/validation-draft-2.txt) (`python3 results-aws-action/history/validate_draft2.py`).

> **Superseded for H1 and H2 by [the amendment](AMENDMENT-1.md).** This file reviews draft 2 and is kept as a record. Wherever it says **two machines**, the study now uses **four**. Sections 2 to 4 on H3 and size still apply.

> **Known error, 2026-12-24.** Section 1 says that differences between the services can only make the t-test stricter. That is wrong when the noise differs too: the test can then accept H1 falsely in far more than 5% of studies. The "Go" for H1 and H2 rested on that argument and was withdrawn. **The correct statement:** the t-test needs the same effect in every service and allows only the noise to differ. When both differ, a noisy odd service moves the average up and the spread down at the same time, and the error reaches 25% ([COMMON-MEAN.md](COMMON-MEAN.md)). The study now uses Banerjee's method and a test on the machine averages, which must agree. The text below is kept as it was written.

## Decision

| | Decision | Why |
| --- | --- | --- |
| **H1**, the best pod flips with the goal | **Go**, confirmatory, test unchanged | Its error rate is right for the claim we make: these eight services on these two machines |
| **H2**, matching the score to the goal | **Go**, confirmatory, after H1 as registered | Same reasoning. It will probably fail, and that is allowed |
| **H3**, eBPF is not needed | **No-go as a test. Exploratory** | No rule we tried keeps its error rate for the claim worth making |
| **The study** | **Go**, once the author has approved and committed the amendment | H1 does not depend on H3 |

## 1. Where 12% and 11-42% come from

They answer a question we do not ask. In those simulations each study drew eight services from an imaginary population in which **most services are fine and a few are extreme**, with the
population's average exactly at the boundary. Eight draws often miss the extreme ones. The study then sees eight fine services and says so. That is true of the eight and false of the population.

| Case | Claim made | False for the population | **False for the eight services** |
| --- | --- | --- | --- |
| H1, a few services far below 0 | 10.8% | 10.8% | **0.0%** |
| H3, losses of 20 points in few services | 10.6% | 10.6% | **0.0%** |
| H3, losses of 50 points in few services | 43.6% | 43.6% | **0.0%** |

The 43.6% is simple arithmetic: if one service in ten loses 50 points, the average loss is 5, and all eight are fine with probability 0.9^8 = 43%. No test can see a service that is not in the study.
[Bahadur and Savage](https://repository.ias.ac.in/27021) proved the general point in 1956: without limits on the shape of a population, no useful test of its mean exists.

**Why the t-test is safe for the eight.** Their true effects are then fixed numbers, and only the readings vary. If the average effect is zero, the top of the t-statistic is noise around zero, while real differences between the services only make the
bottom larger. So the test rejects less often than 5%, not more. For services with unequal noise and the same effect, [Ibragimov and Müller](https://spiral.imperial.ac.uk/entities/publication/651db680-95fd-4163-b596-ae55ddef49aa) (Theorem 1, after Bakirov and Székely) show that the one-sided 5% test
stays valid for up to 14 groups with normal values. We have 8. Both at once is covered by simulation only.

| H1, true average over the eight is zero | t-test (registered) | Randomisation | Interval for fixed services |
| --- | --- | --- | --- |
| No effect anywhere | 5.2% | 5.2% | 4.9% |
| Large effects that cancel out (three cases) | 0.0% | 0.0% | 4.7-5.3% |
| One service five times as noisy | 3.3% | 4.8% | **9.2%** |
| Occasional readings three times too slow | 4.5% | 4.8% | 4.7% |
| Blocks of a run move together / steady drift | 4.7% / 4.8% | 4.9% / 4.6% | 4.7% / 1.4% |
| **Machines differ by 5% / 10% (sd)** | **16.7% / 28.3%** | 16.5% / 28.0% | 14.4% / 22.2% |

- **The registered test stays.** The interval for fixed services would confirm H1 far more often (97% against 75% for the p99 half at half the pilot's effect), but it fails when one service is noisy. Switching to it now would also be
  a change in our favour.
- **The randomisation test is added as a check.** It uses only the random order of the actions, not normal values. Each block of run 1 is swapped together with its mirror image in run 2, which gives 24 units. It is exact if the two actions
  never differ, and for "zero on average" it is only valid in large samples ([Wu and Ding](https://arxiv.org/abs/1809.07419), who treat stratified experiments but not our exact design). It cannot change the outcome.
- **The last row is a real limit.** Two machines say nothing about machines in general. H1 is a claim about the two machines used.

## 2. The "bad run" rule for H3

**Definition.** Let x(1) ≤ ... ≤ x(8) be the services' average differences (ours minus eBPF) and G the largest gap between the two pods seen in any run. Replace x(5) by x(5) − G/8, then test whether the mean is above −5 points. G/8 is what one bad setting out of eight costs a service.

**Justification: weak.** Adding imaginary observations is an old idea for rates that come out as 0: [Agresti and Coull](https://math.unm.edu/~james/Agresti1998.pdf) add two successes and two failures, and [Phipson and Smyth](https://arxiv.org/pdf/1603.05766) add one to permutation counts. But neither result
covers a t-test on losses. **We know of no publication that supports this rule.** One bad run rather than two, and the middle service rather than another, were chosen because they looked good in our simulations.

**Assumptions it needs:** runs disagree independently of each other; the largest possible loss was seen; the eight services and two machines are all we talk about.

**The first of these is doubtful.** In the pilot, disagreements came in clusters. For the mean, 8 of 13 were in one service (productcatalog). For p99, all 4 came from one condition, one in each of the four services.

**Compared on new cases.** None was used to choose the rule. The bar was written into the script before its first run: at most 6% false acceptance in every case in the first two groups.

| True loss 5 points: H3 accepted, worst case per group | t-test | **Bad run** | Agreement | Sign flips | Stringer | Betting |
| --- | --- | --- | --- | --- | --- | --- |
| Runs independent (7 cases) | 13.4% | **5.2%** | 1.6% | 12.8% | 3.2% | 1.8% |
| State shared by runs on a machine (4 cases) | 56% | **56%** | 56% | 56% | 56% | 56% |
| Wider population of services | 40% | **40%** | 40% | 40% | 40% | 40% |
| *H3 true, loss 1 point in rare large steps* | 96% | 88% | 86% | 93% | 84% | 52% |

- **Stringer's bound** comes from auditing, where most items have no error and a few have large ones ([overview](https://www.nap.edu/read/1363/chapter/3)). It is the closest established method and does about as well as our rule.
- **Betting** ([Waudby-Smith and Ramdas](https://arxiv.org/abs/2010.09686)) is exact for independent losses below a known limit. With the seen gap as the limit it is not strictly exact. With no assumption about the limit, the form used here never accepts H3 with 72 runs.
- **Randomisation does not help H3.** The order of actions is random, but which pod a score names is not. So the design gives no basis for how often the scores would disagree.

**Result: the bar was missed, so H3 becomes exploratory.** With independent runs the rule was fine (5.2%). With clustered disagreements every method fails, because it is the data that are missing, not the right formula.

*Is it fair that H1 survives when machines differ and H3 does not?* H1 says something **can** happen, and showing it on these machines is enough. "eBPF is not needed" says something bad **will not** happen, and its value lies in the
cases nobody tested. That claim cannot be limited to two machines and stay useful.

## 3. What happens to H3

It is estimated, never decided: average difference, 90% interval, in which services the scores named different pods, the worst and best single run. The report prints "no conclusion that eBPF is or is not needed". A confirmatory version needs many more
services, machines and kinds of load, in a study of its own.

The order goes back to the registration: H1, then H2, each at 0.05. Holm's correction is no longer needed. The bad-run rule is dropped.

## 4. The ±10% threshold

**It no longer touches any outcome.** Direction is one question (is there an effect?), size another (is it large enough to matter?). "Too small to matter" is gone as an outcome of a hypothesis.

**Why 10%:**

- **It matches the 5-point margin the author had set before.** In the pilot's D setting, 43% (p99) and 55% (mean) of the latency is left after the better action. Ten per cent of that is 4.3 and 5.5 points of latency removed.
- **An operator could not see less.** Two single 20 s readings differ by chance by about 17% at p99 and 10% on the mean (one standard deviation).

It remains a judgement about these pods, not a service-level objective.

| Limit | In points, p99 / mean | Pilot-sized effect shown to be larger: p99 / mean | No effect shown to be smaller: p99 / mean |
| --- | --- | --- | --- |
| 5% | 2.2 / 2.8 | 99% / 82% | 0% / 4% |
| **10%** | 4.3 / 5.5 | 96% / **37%** | 3% / 61% |
| 15% | 6.5 / 8.3 | 89% / 7% | 21% / 95% |

**So expect this:** even if the pilot was right, the mean half of H1 will probably be shown to *exist* but not to be *larger than 10%*. The pilot's effect on the mean was only about 16%.

## 5. Reversal in single services

"Not of most services" was wrong for five of eight, which is a majority. Now the count is always reported, next to a **predefined 75% consistency threshold** (6 of 8, or 6 of 7), met or not met. It is not a test. Chance of meeting it: 96% with the pilot's
effect, 39% with half of it, 14% if only one half of H1 is real, 0.7% if nothing is.

## 6. What the study can and cannot establish

| | Can say | Cannot say |
| --- | --- | --- |
| **Eight services** | What happens on average in these eight, and in how many | Anything about other services. They are the suitable ones of one demo application, not a random sample |
| **Two machines** | What happened on these two `c6i.2xlarge` | How much machines vary, or other node types, kernels or schedulers |
| **Synthetic neighbours** | That two pods with these CPU patterns *can* swap order | How often real neighbours look like this |
| **Health checks** | Time for a small request to get a CPU and answer | **Latency of real user requests**, which also has application work, calls to other services, queues and network |
| **Freezing a pod** | Which pod to stop | What throttling, moving or resizing does, unless halving agrees |

The wording to use: *"For small health-check requests to eight services of one demo application, with two synthetic neighbours on one CPU, the better pod to freeze differed between p99 and mean latency."* **Never "production latency" or "user latency".** That needs real requests
through the application, real neighbours and a second application.

**Why it is still worth running:** one clear case is enough to show that scoring root-cause methods against a single right answer can mislead. How often that happens is the next study's question.

## Still open

- The study's true effect with spread requests is unknown.
- Nobody but the assistant has checked this. A statistician should read sections 1 and 2.
