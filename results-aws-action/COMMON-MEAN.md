# Does the t-test support a claim about the average of eight different services?

2026-12-24, before any study run. Written by the AI assistant that designed the study, after an independent AI-assisted review raised the point. It examines draft 2, whose code is kept in `history/`.

> **Historical record. What counts is [the amendment](AMENDMENT-1.md).** This file proposed Banerjee's test alone, with two machines and two runs per service on each. **Superseded:** the study uses **four machines** with one run per service on each, a second test on the machine averages must agree, and all 32 D runs are needed. The passages concerned are marked below. The finding about the t-test (sections 1 to 3) still stands.
Numbers: [common_mean.txt](common_mean.txt), from `python3 results-aws-action/common_mean.py`.

## Answer

**No.** The registered t-test cannot carry the claim "on average over these eight services". The review is right, and section 1 of [REVIEW.md](REVIEW.md) was wrong.

| | Recommendation |
| --- | --- |
| **H1** | Keep it confirmatory, but test it with **Banerjee's interval (1960)**, which is proved for unequal effects and unequal noise together, if runs are independent and normally distributed |
| **D setting** | **4 runs per service instead of 2**, because the new test takes the noise from repeated runs of the same service |
| **H2** | **Exploratory.** It has the same fault, and seven of its eight settings have one run per service, so this design cannot support such a test |
| **H3** | Stays exploratory |
| **Registered t-test** | Still reported, with the weaker statement it supports |

## 1. The counterexample

The review's script did not reach the assistant, so this is a reconstruction from its description, run through the study's own `decide()`. Seven services have a true effect of +c and one has −7c. The average is exactly 0, so H1 is false. The other half of H1 is certain.

| Noise of the odd service's value | 1 c | 2 c | 3 c | 4 c | **5 c** | 6 c | 8 c | 12 c |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| H1 falsely holds, noise of the others 1 c | 0.0% | 0.3% | 2.5% | 6.0% | **10.5%, 10.4%** | 14.8% | 17.7% | 19.7% |
| The same, noise of the others 0.2 c | 0.0% | 0.5% | 4.2% | 9.5% | | 18.6% | 23.7% | **25.5%** |

The 5 c column is two independent seeds with 20,000 studies each, next to the review's 10.44%. H2 goes through the same code and fails in the same way (up to 25%).

**Why.** When the odd service happens to read high, two things happen at once: the average rises above 0, *and* the eight values move closer together, so the spread the test divides by shrinks. `REVIEW.md` said differences between services can only make the spread larger. That is
true on average, but the average and the spread are not independent here. The simulations behind it had unequal effects or unequal noise, never both.

## 2. What the theorem covers

[Ibragimov and Müller](https://spiral.imperial.ac.uk/entities/publication/651db680-95fd-4163-b596-ae55ddef49aa), Theorem 1, needs independent normal values with a **common mean** and allows only the variances to differ. "The average of eight different effects is zero" is outside it.

| What is really false | Worst error found, 4,000 random sets of effects and variances | Covered by the theorem? |
| --- | --- | --- |
| All eight effects are equal, and zero or negative | not above 5% | Yes |
| No service has a positive effect, sizes may differ | 4.7% | No, simulation only |
| **The average effect is zero** | **18.4%** (25.5% in the counterexample) | **No** |

So a significant t-test supports only this: *not all of the eight effects are zero or negative.* For H1 that is weak. The service that shows the p99 half need not be the one that shows the mean half.

## 3. Is it plausible here?

**The ingredients are real.** From the pilot, one reading per action and run (log ratio, positive as H1 predicts):

| p99 | Effect, 4 registered runs | Noise (sd) | Range over 7 trial conditions |
| --- | --- | --- | --- |
| currency | +0.26 | **0.392** | **−0.70** to +0.48 |
| recommendation | +0.35 | **0.013** | −0.68 to +0.40 |
| cart | +0.63 | 0.329 | −0.21 to +0.87 |
| productcatalog | +0.21 | 0.143 | −0.11 to +0.56 |

Noise differs by a factor of about 30 (from only four runs each, so roughly), and the noisiest service is also one whose effect turned negative in other conditions. The mean is calmer: noise 0.015 to 0.065, effects +0.08 to +0.27.

**The exact combination looks uncommon.** We drew 1,000 sets of eight services from these four, with their own effects and noise, and shifted each set to an average of zero. The t-test's error was above 6% in 0 to 2% of the sets, and usually close to 0. The worst set reached 21%.

**It cannot be ruled out.** Four of the eight services (ad, checkout, payment, shipping) were never measured with only one pod frozen, and two of those, ad and payment, are the ones that hit their own CPU limits. Checking the variances after the study would not repair
this either, because the choice of test would then depend on the data.

## 4. Alternatives

The rule was written into the script before the first run: a test may carry the average claim only if (a) it is **proved** for unequal effects and unequal variances, and (b) it accepts H1 falsely in at most 6% of studies in every case. Power plays no part.

| Test | Noise taken from | Proved? | Worst error | Result |
| --- | --- | --- | --- | --- |
| Registered t-test | Differences between services | Only with a common mean | 23.1% | Fails |
| Welch-Satterthwaite | Repeated runs of each service | No, an approximation | 7.1% | Fails |
| **Banerjee** | Repeated runs of each service | **Yes** | **2.5%** | **Passes** |

The randomisation check is no way out: it is exact only if freezing either pod gives the same latency in *every* block, not if the effects cancel on average.

**The method.** For service *i* with nᵢ runs, average x̄ᵢ and variance sᵢ², the average effect is above 0 if

> mean(x̄ᵢ) − (1/8) · √( Σ tᵢ² sᵢ² / nᵢ ) > 0, where tᵢ is the one-sided 5% point of Student's t with nᵢ − 1 degrees of freedom.

[Banerjee (1960)](https://dspace.isical.ac.in/items/466c5e61-19d1-454c-9f72-733591165967), equation 10, proves for independent samples that the two-sided interval covers any linear function of *k* normal means at least as often as stated, for all variances. By symmetry each side errs at most half as often. It
is a published method used unchanged, with nothing to tune. Both halves of H1 must pass, as registered.

**It still assumes** that runs of a service are independent and close to normal. It does not assume that blocks *within* a run are independent. The claim remains limited to these eight services and the machines used. *(Superseded: this file assumed two machines. The study uses four and tests the differences between them.)*

## 5. Why four runs

With two runs per service, tᵢ is 6.31. With four it is 2.35. For independent, normal runs the error stays at or below 5% either way. Only the precision changes.

| H1 accepted | t-test, 2 runs | Banerjee, 2 runs | 3 runs | **4 runs** |
| --- | --- | --- | --- | --- |
| Pilot's effect | 95-99% | 42-90% | 98-100% | **100%** |
| Half of it | 36-46% | 5-29% | 55-86% | **74-92%** |
| A quarter of it | 6-8% | 0-5% | 15-36% | **29-51%** |

The ranges cover three assumptions about noise: as in the gate runs, as in the pilot, and as in the pilot with all of it between runs.

**To be disclosed: this raises the chance of a positive result.** It does so through more measurement, not a weaker test, and it is decided before any study run. Four rather than three keeps two runs per service on each machine, each random order paired with its mirror image *(superseded: one run on each of four machines)*. Cost: 16 more
runs (88 instead of 72), about 2.2 hours and under $1.

## 6. What stays valid without a common mean

| Statement | Valid? |
| --- | --- |
| H1 on average over the eight services, by Banerjee | **Yes**, for independent and normal runs. *(The study now also needs the machine averages to agree)* |
| H1 on average, by the registered t-test | **No** |
| "Not all of the eight effects are zero or negative", by the t-test, for each half | Yes, by simulation only |
| "The two actions differ in at least one block", by randomisation | Yes, exact given the random order of the actions |
| Averages, single services, the 75% count, size, halving | As description |
| H2 on average | **No**, exploratory |
| eBPF is not needed (H3) | **No**, exploratory |
| Other services, other machines, production latency | **No** |

## 7. Changes proposed for draft 3

*As proposed at the time. Superseded where marked.*

1. **H1:** Banerjee's test at one-sided 0.05 for each half, both needed. Its interval also replaces the t interval for size and for halving. *(Superseded: the t-test on the four machine averages must agree, for halving too.)*
2. **D setting:** 4 runs per service, two per machine *(superseded: one on each of four machines)*. Runs 3 and 4 get a new random order and its mirror image. The other seven settings are unchanged. 88 runs in all.
3. **H2:** exploratory: averages, differences per service and in how many services matching won. No p-value and no pass or fail. H1 is then the only confirmatory hypothesis.
4. **Missing data:** a service needs at least 3 valid D runs, with both machines represented, and uses its own nᵢ and tᵢ. Fewer than 7 services: inconclusive. *(Superseded: without all 32 D runs H1 is not evaluated.)*
5. **"Contradicted":** draft 2 says the chance of *any* false claim is 5%, but its own [validation](history/validation-draft-2.txt) shows a false "contradicted" in 9.4% of studies when nothing is real, because either half can trigger it. Use 0.025 per half (Bonferroni).
6. **Registered t-test:** reported next to H1 with the statement from section 6. It cannot change the outcome.
7. **Text:** correct `REVIEW.md` section 1 and the error rates in the amendment, and list all of this under "What must be disclosed".

This changes a registered test after registration, though before any study run, because of an error by the assistant. The paper should say so.
