# Culprit attribution pilot: pre-registration

Drafted 2026-12-22, registered 2026-12-23 by the commit that adds this file, before any run that counts. The smoke and
calibration runs described below do not count.

## Question

When a service waits for CPU, does eBPF scheduler attribution name the pod that caused it more often
than the best method that needs no eBPF?

The paper localises the *victim*. Its one culprit experiment (Block F) used a culprit that was the only
busy pod on the victim's CPU, so CPU usage alone gave it away. The paper then says that naming the
culprit "requires scheduler attribution", without testing it. This pilot tests that sentence.

The pilot decides whether a full study is worth running. It is not evidence for a paper by itself.

## What is already known

- **CPI² (Google, EuroSys 2013)** correlates suspects' CPU usage with the victim's slowdown and can
  throttle the suspect to help the victim. Throttling a suspect is therefore not a new idea, and its
  correlation method has to be a baseline.
- **SchedBlame (arXiv 2609.02052)** charges the victim's waiting time to whoever ran meanwhile. Its
  preliminary evaluation measures overhead on Redis, not whether it names the right culprit. No code
  link was found, and it was tested on 4.18 and 5.10 kernels with cgroup v1, so we would reimplement
  the idea.
- **Still to read before claiming novelty:** arXiv 2511.08803 and 2604.03145.

The possible contribution is the comparison: attribution with and without eBPF, on cases built so that
CPU usage misleads, with the answer checked by removing the suspect.

## Feasibility probe (2026-12-22, on the pilot VM)

Synthetic processes in temporary cgroups, 6-7 s per case, one CPU, kernel 6.8.0-155. The victim worked 1 ms
then slept 9 ms; the culprit ran 5 ms on, 15 ms off. No pods were involved. These numbers chose the
scenarios and scores below, so they are not evidence for either side.

| Innocent pod on the same CPU | CPU used: innocent / culprit | Summed blame on culprit | Blame from waits > 1 ms on culprit | Score without eBPF: innocent / culprit |
| --- | --- | --- | --- | --- |
| Low priority, always busy (`cpu.weight` 1) | 4569 / 1687 ms | 80% | 76% | 197 / 5097 |
| Equal priority, 0.2 ms slices | 2965 / 1486 ms | 48% | 83% | 515 / 556 |

(The last column comes from separate probe runs.)

1. **CPU usage names the wrong pod in both cases.**
2. **Summing all waiting time can also mislead.** With short slices, the innocent pod collected half of the
   blame, although alone it gave the victim a p99 wake-up delay of only 0.3 ms, against about 3 ms with the
   culprit present. Counting only waits above 1 ms fixed this.
3. **There is a strong baseline without eBPF.** `/proc/<pid>/task/<tid>/schedstat` gives run time and number
   of slices. A task that runs in slices of length L delays a random arrival by about usage × L / 2. With
   priority included, this separates the first case clearly and the second hardly at all.
4. **An idle CPU is a bad control in this VM.** Wake-up p99 was 2-4 ms on an otherwise idle CPU but 0.1 ms
   when a `cpu.idle=1` spinner kept it awake.

## Design

**Testbed.** One `c6i.2xlarge` node (8 vCPU, 16 GiB, x86-64, Ubuntu 24.04) in ap-south-1 with one-node k3s and
Online Boutique v0.10.7 with 30 users, as in the paper's cost blocks. The tools were built and tested on the
Lima VM (6 vCPU, arm64), which can also run the whole pilot.

**CPU layout.** The application uses a small fraction of the node, so an unpinned hog would find a free CPU
and cause no contention. Instead of pinning threads to one CPU as in the paper, the pilot uses cpusets and
lets the scheduler place threads inside them. `run_culprit.py` derives the sets from the CPU topology, so that
no two sets share a physical core:

| Set | c6i.2xlarge | Lima VM | Contents |
| --- | --- | --- | --- |
| Shared pool | 0 | 0 | the victim, the culprit, the innocent pod in C and D, and a `cpu.idle=1` spinner that keeps the CPU awake (outside Kubernetes, not a candidate) |
| Elsewhere | 1, 2, 5, 6 | 1-4 | the innocent pod in B and E |
| Control | 3 and 7, one core | 5 | the collectors and the latency probe |

Other application pods stay unpinned on all CPUs, so on AWS they can also run on
CPU 4, the pool's hyper-threading sibling.

**Candidate pods.** Four pods with the same image, `cand-1` to `cand-4`, start before the first run and stay
idle until told what to do. Three are Burstable with the same CPU request, and their roles are drawn at random
per run. The fourth is BestEffort, because QoS class is fixed at creation: it is the innocent pod in C and
idle otherwise. All busy pods in a run start at the same moment, so neither a pod's name and age nor
"whatever changed" gives the answer away.

**Victims.** currencyservice, productcatalogservice, cartservice, recommendationservice, as in the paper.

| Scenario | Culprit | Innocent busy pod | Purpose | Runs |
| --- | --- | --- | --- | --- |
| A Plain | 2 threads, always busy | none | Sanity: every method should succeed | 8 |
| B Busy elsewhere | 1 thread, 5 ms on / 15 ms off | 3 busy threads elsewhere | Usage misleads; co-location solves it | 8 |
| C Low priority | as B | BestEffort, 1 busy thread, shared pool | Usage and co-location mislead; priority solves it | 16 |
| D Short slices (exploratory) | as B | equal priority, 1 thread, 0.2 ms on / 0.3 ms off, shared pool | Usage, co-location and priority mislead; slice timing differs | 16 |
| E No culprit | none: the victim's own `cpu.max` is cut | 3 busy threads elsewhere | The right answer is "nobody" | 8 |

A and B use 4 victims × 2 repeats, C and D 4 × 4, E 4 × 2: **56 runs**, in a seeded random order.

**One run (A-D), 4.5 min with cool-down.**

1. 45 s baseline.
2. 60 s contention. Every method makes its diagnosis from this window only.
3. Three 30 s interventions in random order, each followed by 15 s of normal contention: freeze the culprit
   (`cgroup.freeze`), freeze the innocent pod (an idle candidate in A), or freeze nothing.
4. 30 s cool-down.

Scenario E stops after step 2 (2.25 min). Total machine time is about **3.9 h**, plus about an hour for setup and
the gates: under $2 at $0.34/h.

**Latency.** fortio sends gRPC health checks to the victim at 100 requests/s from the control CPUs. This exercises the
victim's wake-up path directly; the 30 simulated users give too few requests for a p99 in 30 s.

## Methods compared

All methods are told who the victim is. The pilot tests attribution only, not victim detection. The candidates
are every pod on the node except the victim and the load generators.

| | Method | Needs eBPF |
| --- | --- | --- |
| N1 | Usage: the largest rise in CPU use | no |
| N2 | CPI²-style: correlation of the suspect's CPU use with the victim's PSI `cpu.some`, 1 s rows | no |
| **N3** | **Expected delay: CPU use on the victim's CPUs × mean slice length × effective priority** | **no** |
| E1 | Summed blame: all victim waiting time, charged to whoever ran (SchedBlame's idea) | yes |
| **E2** | **Slow-wait blame: the same, counting only waits longer than 1 ms** | **yes** |

**N3 and E2 are the primary comparison.** The others are reported.

- *Effective priority* for N3 is the ratio of `cpu.weight` at the level where the two pods' cgroup paths part,
  capped at 1. A pod's own `cpu.weight` is not enough: on the VM the victims have weights 4-8
  inside a Burstable slice of weight 66, while all BestEffort pods share one slice of weight 1.
- *CPU use on the victim's CPUs* comes from the last-CPU field of `/proc/<pid>/task/<tid>/stat`, sampled at 10 Hz.
- *Quota first.* If more than half of the victim's stall time (PSI `cpu.some`) was its own CPU quota (`cpu.stat`
  `throttled_usec`), every method answers "nobody". This needs no eBPF, and the blame probe needs it: no stable
  tracepoint reports throttling, so it charges throttled time to whoever ran. Results in E are also shown
  without this rule.
- *"Nobody"* is allowed. A method abstains when its top score is below 3 times the largest score that any
  candidate had in a healthy 5 s window of the same run, or below a small floor. The floor is needed because
  idle candidates score almost zero when healthy: N1 0.02 cores, N3 0.02 ms, E1 and E2 1 ms/s. N2
  instead abstains when no correlation is positive.

**Why not `perf` or ftrace?** They can record the same scheduler events without eBPF, so they could
reproduce E1 and E2 exactly, at a different cost. If E2 wins, the honest claim is "per-event scheduler data is
needed", and eBPF is the cheap way to get it. The gates below use `perf sched` as the reference, and the
full study must measure its cost.

## Outcomes

**Primary.** Top-1 culprit accuracy of N3 and E2 in C (16 paired runs).

**Exploratory.** The same in D, without a verdict: calibration found no load at which the innocent pod is clearly
innocent (see "Scenario D" below).

**Validation.** Relief = victim p99 with nothing frozen minus p99 with a pod frozen, within the same run. A
run's label is confirmed when freezing the culprit gives more relief than freezing the innocent pod.
Baseline p99 is not used for this, because it is a different state of the CPUs.

**Also reported.** Accuracy of all five methods per scenario; wrong accusations in E; relief from freezing the
pod that each method named; CPU time of each collector.

## Decision rule

Applied to C only, from the number of correct runs out of 16:

| Verdict | Rule |
| --- | --- |
| Per-event data needed | E2 ≥ 13 and N3 at least 5 below E2 |
| Not needed | N3 ≥ 13 and N3 no more than 2 below E2 |
| Unclear | anything else |

Simulated chance of each verdict (40,000 draws, runs correlated within victim, ICC 0.1):

| True accuracy E2 / N3 | Needed | Not needed | Unclear |
| --- | --- | --- | --- |
| 0.95 / 0.95 | 0.00 | 0.96 | 0.04 |
| 0.95 / 0.80 | 0.15 | 0.50 | 0.35 |
| 0.95 / 0.70 | 0.41 | 0.21 | 0.39 |
| 0.95 / 0.50 | 0.85 | 0.01 | 0.13 |
| 0.95 / 0.30 | 0.97 | 0.00 | 0.03 |
| 0.70 / 0.70 | 0.05 | 0.28 | 0.67 |

The pilot reliably sees a large gap or none. It cannot resolve a gap of 0.15-0.25; that needs the full study.

**What happens next, decided now**

- **Needed in C:** run the full study. Its claim is limited to culprits hidden by priority.
- **Not needed in C:** make no claim that eBPF is needed to name culprits. Write up N3 as a method that needs no eBPF,
  and correct the paper's sentence that naming the culprit "requires scheduler attribution". Slice timing stays an
  open question, because D cannot settle it.
- **Unclear in C, or E2 below 13:** stop and find out why before any larger study.
- **Labels confirmed in fewer than 12 of 16 runs of C:** no verdict. Its "culprit" was not what slowed the victim.
- **D, whatever it shows,** can suggest a follow-up study but not support a claim.

## Before the first run

Gates 1-5 use smoke runs that are thrown away. If one fails, change the design before registering, not after.

1. **Blame is right.** `collector/core/validate_blame.py` works out from raw `perf` events who ran during each wait
   and compares it with the probe. Limit: 5% on every share above 2%, in three 30 s recordings. **Passed on the AWS node**
   (kernel 7.0.0-1021-aws, 66,000-67,000 waits per recording): largest differences 1.2%, 2.7% and 1.2%
   (`validate_blame_1.json` to `_3.json`). On the VM (kernel 6.8, one 10 s recording): 0.2%.
2. **Contention is real.** In A, victim p99 with nothing frozen is at least twice its p99 with the culprit
   frozen, for all four victims. If not, shrink the shared pool to one CPU. **Failed with two CPUs, passed with
   one**, 30 s phases on the AWS node:

   | Pool | currency | productcatalog | cart | recommendation |
   | --- | --- | --- | --- | --- |
   | 2 CPUs | 3.6× | 2.7× | **1.6×** | 3.7× |
   | 1 CPU | 16.3× | 5.0× | 2.3× | 6.6× |

3. **The probe is clean.** fortio's health checks work on all four victims at 100 requests/s without causing
   throttling. **Passed, with one exception to report:** no health check failed, and three victims were never
   throttled. currencyservice (limit 0.2 CPU) is throttled now and then with or without the probe: 280 ms in 20 s without
   it, 124 ms with it. Lower rates did not remove this, so the rate stays at 100.
4. **Freezing is safe.** No container restarts and no failed liveness probes. **Passed.**
5. **The collectors are light.** Blame probe and `/proc` sampler together use less than 10% of one CPU.
   **Passed:** 0.6% and 1.1%.
6. **Freeze and register.** Commit and push this file with the code, then start.

## Changed after seeing smoke runs

None of these runs count towards the results.

- **Pool of one CPU instead of two**, by the rule in gate 2. The loads in B-D were halved with it (one
  thread instead of two), because two threads each would saturate a single CPU and usage would no longer mislead.
- **N3's floor went from 1 ms to 0.02 ms.** The first value was a guess in the wrong range: in the VM smoke runs, N3
  ranked the culprit first in D and then abstained. This change favours the method without eBPF.
- **The latency probe got its own core.** It had shared one with a busy CPU.
- **Leftover load between runs** was a bug in the workload, fixed. The runner now also rejects a run if
  any candidate is busy in the baseline.
- **D became exploratory and its innocent load changed**, see the next section.

**What we expect.** Correct answers in the smoke and calibration runs, one short run per victim and setup:

| Runs | N3 | E2 | Labels confirmed |
| --- | --- | --- | --- |
| C, two CPUs | 4 of 4 | 4 of 4 | 3 of 4 |
| C, one CPU (as registered) | 4 of 4 | 4 of 4 | 4 of 4 |
| D, two CPUs | 4 of 4 | 4 of 4 | 4 of 4 |
| D, one CPU, 200/100 us: CPU almost full | **0 of 4** | 4 of 4 | 2 of 4 |
| D, one CPU, calibration round 1 | 12 of 12 | 12 of 12 | 12 of 12 |
| D, one CPU, calibration round 2 | 12 of 12 | 12 of 12 | 3 of 12 |

We therefore expect "not needed" in C. The one setup where N3 failed is the one where the short-slice pod kept
interrupting the culprit, which cut the culprit's mean slice from about 3.4 ms to 0.35 ms. "Correct" there means naming the
pod we built as the culprit, which freezing confirmed in only 2 of 4 runs.

### Scenario D: load of the innocent pod (rule written 2026-12-22, before the calibration runs)

Four final-design smoke runs of D with one CPU showed that its "innocent" pod was not innocent. Its load (0.49 CPU) and
the culprit's (0.22) nearly fill the CPU, and freezing it helped more than freezing the culprit for two of four
victims. D in that form (0.2 ms on / 0.1 ms off) could therefore not be registered. In the same runs N3 named the wrong pod 4 times of 4 and
E2 the right one 4 of 4, while with two CPUs both had been right 4 of 4. So the outcome of D depends on this load,
and the load must not be chosen by looking at the methods.

Calibration: 200 us on, and 200, 300 or 400 us off, one run per victim each. Take the **highest** load for which

1. the innocent pod uses more CPU than the culprit for all four victims (usage still misleads), and
2. freezing the culprit gives more relief than freezing the innocent pod for all four victims, and the median of
   innocent relief / culprit relief is at most 0.5.

Only freeze results and CPU use are looked at until the load is chosen. If no load qualifies, D is redesigned.

**Round 1: no load qualified.** The usage and relief conditions held for all four victims at every load, but the median
ratio was 0.82, 0.62 and 0.65 for 200, 300 and 400 us off (limit 0.5). The two delays are not additive: while the
innocent pod runs, it stretches the culprit's 5 ms burst, so freezing either one removes the shared part.

**Round 2 (rule written before its runs, last round).** The culprit keeps its 5 ms bursts but makes them half as often
(35 ms off, about 0.12 CPU), so the innocent pod can be lighter and still use more CPU. Innocent loads: 50 us on and
50, 100 or 200 us off. Same two conditions, again the highest load that qualifies, again without looking at the
methods. The chosen load is then repeated once per victim with a new seed and has to qualify again. If no load
qualifies, or the repeat fails, D is run as exploratory only and gets no verdict.

**Round 2: no load qualified.** The median ratio was 1.20, 1.17 and 1.18 for 50, 100 and 200 us off, and freezing the culprit
gave more relief for only one of four victims at each load. **D is therefore exploratory.** It uses the original culprit and
the round 1 load with the lowest ratio, 200 us on and 300 us off (0.62). This was fixed before looking at any method's answers in
the calibration runs.

## Code

| Piece | File |
| --- | --- |
| Blame probe (E1, E2) | `collector/core/blame.bpf.c`, `blame.c`, `blame.h` |
| Check against `perf` | `collector/core/validate_blame.py` |
| `/proc` sampler (N1-N3) | `collector/core/threads.c` |
| Candidates' workload | `faults/burn.c` |
| Runner | `scripts/run_culprit.py`; on AWS through `scripts/aws/run_culprit.sh gates`, then `run` |
| Analysis | `analysis/culprit.py` (`--selftest` checks it on synthetic runs with known answers) |

The paper's collectors are unchanged.

## Known limits

- Synthetic culprits on one node type and one kernel. Scenarios C and D were chosen because usage misleads there; how
  often that happens in production is unknown, and the pilot cannot say.
- When two pods slow a victim together, their delays are not additive and "the culprit" may not be one pod. The pilot scores
  a single culprit, so it cannot credit a method for naming both.
- D's 0.2 ms slices and E2's 1 ms threshold were both chosen from the probe on the VM. The full study needs a
  sweep of both and a second kernel.
- One culprit at a time. Several culprits, several victims, and cache or memory-bandwidth contention are left
  for later. Scheduler blame cannot see the last two at all.
- The victim is given. An end-to-end result needs the paper's victim ranking in front of this step.
