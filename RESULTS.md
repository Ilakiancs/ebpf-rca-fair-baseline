# Pilot results: 6 December 2026

**Overall verdict:** across three pilots (148 valid runs, 13 fault conditions), eBPF never beat the
best free kernel interface on steady faults. There is one promising exception: very short network
bursts, which 5 s polling misses. It is significant at arm level but not yet confirmed, because the
pre-registered metric failed (pilot 3, below).

On the steady faults, the signal that localised the fault was always already available from a cheap
kernel interface without eBPF:

| Fault | Best signal | Free source | eBPF version |
| --- | --- | --- | --- |
| CPU noisy neighbour | runnable-wait time | PSI `cpu.some`: ~100% AC@1 | run-queue latency: ~100%, r ≈ 0.97 with PSI |
| Packet loss | retransmits | pod netns `/proc/net/snmp`: 100%, even at 1% loss | `tcp_retransmit_skb`: identical counts |
| Packet delay | smoothed RTT | `ss -ti` polling: 67% AC@1, MRR 0.81 | `tcp_rcv_established` srtt: 33–58%, MRR 0.61–0.78 |

eBPF matched the best free source on two of these fault types and was slightly worse on delay. It never beat it.
Application metrics (cAdvisor-style) failed on every fault except in-container CPU stress.

Taken together these support a paper; see "Overall conclusion" and "Pilot 3" at the end.

# Pilot 1: CPU contention

## Setup

- 52 valid runs on Online Boutique v0.10.7, in a single-node k3s VM.
- Victims: currencyservice, productcatalogservice, cartservice and recommendationservice.
- Noisy-neighbour faults at 4 intensities (25%, 50%, 1 and 3 full workers on the victim's CPU), 3 repeats per service.
- One in-container `cpu` fault (40%) per service as a control.
- 90 s baseline and 90 s fault per run.
- One run was invalid (currencyservice OOM-killed during its baseline) and was redone.

## Main result

AC@1 is the share of runs where the faulty service is ranked first. These figures use the
median z-score with a noise floor (variant V3 below):

| Arm | cpu 40% | neighbour 25% | 50% | 1 worker | 3 workers |
| --- | --- | --- | --- | --- | --- |
| A0 app metrics only | 1.00 | 0.25 | 0.00 | 0.08 | 0.00 |
| PSI / cpu.stat only | 1.00 | 1.00 | 1.00 | 1.00 | 0.92 |
| eBPF run-queue only | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| App + PSI (A1) | 1.00 | 1.00 | 1.00 | 1.00 | 0.92 |
| App + eBPF (A2) | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |

Each neighbour cell is 12 runs; each cpu cell is 4 runs.

- **The gap between kernel signals and app metrics is large and holds under every ranker variant.**
  On a noisy neighbour, cAdvisor-style metrics barely move: the victim's CPU usage does not rise, it waits.
- **eBPF does not beat PSI at any level, including the mildest (25%).** Both arms are at the ceiling.
- **The reason is structural.** PSI `cpu.some` for a cgroup measures time its tasks spend runnable but
  waiting, which is what run-queue latency measures. On the faulty service the two series have Spearman
  r ≈ 0.97 at every level (`analysis/corr_psi_runq.py`).

## Ranker sensitivity

This finding matters for the full study. The first analysis used max robust z over the fault window,
the BARO-style default. It ranked badly in every arm, even app-only on the in-container cpu control:

- **mem_bytes:** its baseline spread is near zero, so small garbage-collection steps produce huge z-scores.
- **runq_max_us:** a single slowest-wait sample per window is spiky.

`analysis/analyze.py` reports AC@1 under four scorers (`--scorer v0..v3`):

| Variant | PSI only, neighbour AC@1 | eBPF only, neighbour AC@1 |
| --- | --- | --- |
| V0 max z (as first run) | 0.35 | 0.29 |
| V1 max z + noise floor | 0.35 | 0.67 |
| V2 median z | 0.98 | 1.00 |
| V3 median z + noise floor | 0.98 | 1.00 |

Only V1 shows an eBPF lead, and that comes from max-z noise. No conclusion here should rest on one
scorer. The full study must fix its scorers in advance, use RCAEval's own baselines, and report
sensitivity across scorers.

The noise floor and median aggregation were chosen after seeing the data. That is acceptable for a
go/no-go check, but not for a paper.

## What this means

The question "does eBPF help RCA beyond PSI?" only has an interesting answer where PSI is blind:

- **Network faults** (delay, loss): PSI has no network signal. eBPF can give per-pod TCP retransmits, RTT and drops.
- **Off-CPU waits** (lock or futex contention, slow DNS): PSI does not count sleeping tasks.
- **Culprit attribution:** PSI says a pod is stalled. `sched_switch` can say which task preempted it, which names
  the noisy neighbour, not just the victim.

A second pilot on network faults would reuse everything here (collector, runner, analysis) and decide whether
the paper becomes "where eBPF earns its keep, by fault class". In that framing, the CPU result above
is a finding, not a failure.

## Caveats

- **Test setup:** one arm64 VM, with services running under Rosetta emulation.
- **Small sample:** 3 repeats per service and level, with one probe family.
- **Ceiling effect:** at the mildest level, both kernel arms are at the ceiling, so a fault below 25% could
  separate them. Given r ≈ 0.97, that is unlikely to matter.

# Pilot 2: network faults

## Setup

- 48 valid runs, with 0 invalid.
- Faults: netem on the victim pod's `eth0`, injecting delay (5 ms, 50 ms) or loss (1%, 5%).
- Victims: the same 4 services as pilot 1, with 3 repeats per level.
- Arms, compared fairly:
  - K: kernel counters, meaning PSI plus the pod's `/proc/net/snmp` retransmits.
  - S: `ss` RTT polling.
  - E: eBPF, meaning run-queue probes plus TCP srtt and retransmits per network namespace.
  - Combinations of the above with A0.
- The primary scorer (v3) was fixed before the run, and results are in `results-net/`.

## Pre-registered result: AC@1 by arm, scorer v3

| Arm | delay 5 ms | delay 50 ms | loss 1% | loss 5% |
| --- | --- | --- | --- | --- |
| A0 app | 0.00 | 0.08 | 0.08 | 0.17 |
| K kernel counters | 0.17 | 0.25 | 0.08 | 0.58 |
| S socket polling | 0.75 | 0.33 | 0.08 | 0.00 |
| E eBPF | 0.33 | 0.50 | 0.00 | 0.08 |
| A0+K+S (no eBPF) | 0.75 | 0.33 | 0.08 | 0.58 |
| A0+K+S+E (all) | 0.33 | 0.50 | 0.08 | 0.08 |

Read as written, this is mixed. eBPF wins delay 50 ms, but that win does not survive scorer changes
(see `results-net/sensitivity.csv`). eBPF loses delay 5 ms and loses badly on loss.

## Why the arms disagree: single-signal analysis (exploratory)

`analysis/per_metric.py` ranks the victim by one metric at a time. Results are in `results-net/per_metric.txt`.

| Metric | delay 5 ms | delay 50 ms | loss 1% | loss 5% |
| --- | --- | --- | --- | --- |
| `tcp_retrans_per_s` (snmp, free) | 0.00 | 0.00 | **1.00** | **1.00** |
| `ebpf_rtx_per_s` | 0.00 | 0.00 | **1.00** | **1.00** |
| `ss_rtt_mean_ms` (polling, free) | **0.67** | **0.67** | 0.00 | 0.08 |
| `ebpf_srtt_mean_us` | 0.33 | 0.50 | 0.25 | 0.00 |
| `ebpf_srtt_max_us` | 0.58 | 0.33 | 0.17 | 0.00 |
| `psi_cpu_some` | 0.17 | 0.25 | 0.00 | 0.08 |
| `cpu_usage` | 0.00 | 0.08 | 0.08 | 0.17 |

Values are AC@1 under scorer v3. Under v2, the two retransmit metrics and `ss_rtt_mean_ms` score the same.

- **Loss: one free counter is perfect, even at 1%.** The eBPF retransmit count is the same counter.
  The E arm still scored 0.08 at 5% loss because it also carries noisy RTT and run-queue metrics.
  The ranker scores each service by its single worst metric, so extra noisy metrics let some other
  service win. Adding signals made the RCA worse.
- **Delay: `ss` polling's mean RTT is the best single signal** (MRR about 0.81, against 0.62–0.75 for eBPF srtt).
  Delay on the victim also raises its peers' RTTs. On eBPF srtt mean, another service outranked the
  victim in 14 of 24 delay runs: frontend, the main caller, in 12 of them, and redis-cart and
  currencyservice once each. On `ss`
  mean RTT, a caller outranked it in 8 of 24 runs. The eBPF srtt is sampled per received segment,
  which weights it towards frontend's many busy connections.
  The smoke run that suggested an eBPF advantage did not replicate.

# Overall conclusion

1. **"eBPF improves RCA" holds only against a weak baseline.** Against app metrics, eBPF looks
   transformative, which is how much of the eBPF observability literature evaluates it. Against
   the best free kernel interfaces (PSI, per-netns snmp, `ss`), it added nothing for these five faults.
   A paper making this point, with the fair-baseline methodology as the contribution, is defensible:
   *"Do you need eBPF for microservice RCA?"*
2. **Telemetry dilution.** With max-over-metrics rankers (BARO-style, and the default in many RCA tools),
   adding signals can cut accuracy sharply: 0.58 → 0.08 on 5% loss, with a perfect signal still
   present. Comparisons of telemetry sources are then confounded by the ranker. This needs a
   literature check: multi-source RCA benchmarks such as RCAEval may already report something close to it.

Where eBPF could still earn its place, untested here:
- Signals with no free equivalent: per-peer RTT (which callee is slow), off-CPU lock and futex waits, and
  sub-second bursts that 5 s polling misses.
- Naming the culprit, not just the victim: which task preempted the victim.

A third pilot should target one of these before committing to option 1 alone.

Caveats from pilot 1 apply: one arm64 VM under Rosetta, 3 repeats per cell. The per-metric analysis
was not pre-registered.

# Pilot 3: bursty network faults (pre-registered)

The predictions, primary comparison and decision rule were written to `results-burst/PREREG.md` before any run.

## Setup

- 48 valid runs.
- Two runs were redone because the victim restarted during the fault: the 100 ms × 0.5 s bursts made its
  liveness probe time out, which also broke the fault script. The script now enters the pod
  network through the pause container.
- Faults: netem on for a short burst at the start of every 10 s period: delay 20 ms × 1 s,
  100 ms × 1 s and 100 ms × 0.5 s, plus loss 10% × 1 s as a control.
- Victims: the same 4 services, with 3 repeats each.

## Pre-registered result: not met

MRR is under scorer v3, single metric.

| | 100 ms × 0.5 s | 100 ms × 1 s | 20 ms × 1 s |
| --- | --- | --- | --- |
| `ebpf_srtt_mean_us` | 0.60 | 0.67 | 0.60 |
| `ss_rtt_mean_ms` | 0.51 | 0.72 | 0.69 |
| paired Wilcoxon p | 0.59 | 0.53 | 0.41 |

- **Prediction 1 failed.** The eBPF RTT mean does not beat `ss` by 0.15 MRR at 2 or more levels.
- **Prediction 2 held.** Under bursty loss, both retransmit metrics scored identically (AC@1 0.92).

## Secondary and exploratory results: a burst-length effect

Per-run reciprocal ranks, paired Wilcoxon test (`results-burst/paired_tests.txt`):

| Comparison | 100 ms × 0.5 s | 100 ms × 1 s | 20 ms × 1 s |
| --- | --- | --- | --- |
| E eBPF arm vs A0+K+S (best without eBPF), secondary | **+0.41 MRR, 8/2/2, p = 0.010** | +0.11, p = 0.31 | −0.01, p = 1.0 |
| `ebpf_srtt_max_us` vs `ss_rtt_mean_ms`, exploratory | +0.30, 7/4/1, p = 0.062 | +0.03, p = 1.0 | +0.06, p = 0.73 |

The 8/2/2 and 7/4/1 counts are wins, ties and losses for eBPF.

- **Shortest bursts only.** eBPF's advantage appears at the shortest bursts and fades as bursts get
  longer, as the mechanism predicts: a 0.5 s burst usually falls between two 5 s `ss` snapshots, while
  eBPF sees every segment.
- **AC@1 for the arms at 100 ms × 0.5 s:** eBPF 0.67, best without eBPF 0.17.
- **Survives correction.** The arm-level result holds after Bonferroni correction across the 3 levels
  (0.010 × 3 = 0.03).
- **Not confirmed.** The registered metric (srtt mean) did not carry the effect; srtt max and the arm
  did. This is a hypothesis for the full study to pre-register, not a finding.

## Fault-design flaw found

Steady delay produced no retransmits on the victim. Bursty delay produced 0.06–0.18 per second
(`analysis/burst_drops.py`). Removing the netem qdisc at the end of each burst drops the packets it
still holds. So "bursty delay" was partly bursty loss. That gave the free retransmit counters a signal,
which favours the non-eBPF arms, so eBPF's arm-level win came despite it. For the full study:

- toggle with `tc qdisc change … delay 0ms` instead of deleting the qdisc;
- raise netem's `limit`;
- stagger the burst period against the 10 s kubelet probe period.

# Updated overall conclusion

- **The paper:** *"Do you need eBPF for microservice RCA? A fair-baseline study."*
- **Main result:** on steady faults, PSI, per-netns snmp counters and `ss` polling localise as well as
  eBPF. eBPF's apparent value in the literature comes from comparing it with application metrics.
- **Methods contribution:** telemetry dilution and scorer sensitivity can flip comparisons between
  telemetry sources.
- **Positive case to confirm:** sub-polling-interval transients, the one place where eBPF's
  every-event view should matter by mechanism. It showed a significant arm-level gain at 0.5 s bursts.
  The full study should pre-register:
  - the srtt-max metric and the arm comparison;
  - several burst lengths, including shorter ones;
  - several polling intervals for `ss` (1 s, 5 s).

  The polling-interval sweep shows whether eBPF's advantage is really "polling too slowly".

# Confirmation run: sub-second delay bursts (pre-registered, confirmed)

Pre-registration: `results-confirm/PREREG.md`, written before the first run. Tests: `results-confirm/prereg_tests.txt`
(generated by `paper/make_figs.py`).

- 32 valid runs, 0 invalid. Faults: 100 ms delay for 0.5 s or 0.25 s every 7 s, no-drop toggle (`TOGGLE=change`).
- **Drop artifact fixed:** median victim retransmits during bursts were 0.01–0.02/s (pilot 3: 0.06–0.18/s).

| Hypothesis | Wins/ties/losses for eBPF | Mean RR diff | One-sided p | Rank-biserial r |
| --- | --- | --- | --- | --- |
| H1 (primary): `ebpf_srtt_max_us` > `ss_rtt_mean_ms` (5 s polling) | 26/5/1 | +0.47 | 3.4e-6 | 0.99 |
| H2: `ebpf_srtt_max_us` > `ss1_rtt_max_ms` (1 s polling) | 24/7/1 | +0.36 | 7.1e-6 | 0.98 |
| H3: arm E > A0+K+S+S1 (best without eBPF, with 1 s polling) | 20/10/2 | +0.32 | 1.3e-4 | 0.89 |

AC@1 of arm E: 0.62 (0.25 s bursts) and 0.75 (0.5 s bursts), against 0.25 and 0.44 for the best arm without eBPF.

**Verdict, using the interpretation fixed in advance (H1 holds, H2 holds):** eBPF earns its keep on sub-second
transients, even against 1 s polling. Faster polling narrows the gap but does not close it.

# Overhead experiment (pre-registered in `results-overhead/PREREG.md`)

- 30 runs: six randomised blocks of five configurations, 120 s each, 30 load users, no fault.
- Script: `scripts/run_overhead.sh` → `collector/overhead_load.py`; analysis: `analysis/overhead.py results-overhead --tex ...`.

| Source | CPU, user space (% of a core) | CPU, BPF programs (% of a core) | Node busy (% of 6 cores) |
| --- | --- | --- | --- |
| None (baseline) | 0.00 ± 0.00 | – | 8.1 ± 3.2 |
| Counters (PSI, cpu.stat, snmp), 5 s | 0.08 ± 0.06 | – | 8.0 ± 3.1 |
| `ss` polling, 5 s | 1.68 ± 1.19 | – | 8.7 ± 3.8 |
| `ss` polling, 1 s | 8.04 ± 5.53 | – | 11.1 ± 5.7 |
| eBPF probes (bpftrace) | 0.19 ± 0.11 | 1.42 ± 0.59 | 7.2 ± 3.3 |

- eBPF: about 17k program invocations/s, about 881 ns each (BPF run time only, so a lower bound).
- Host load roughly doubled in blocks 5–6, which widens the intervals; within every block 1 s polling cost at
  least 3.2× eBPF, and counters stayed below 0.2%.
- Node busy and frontend latency: no detectable difference from baseline (all p > 0.25), but the variation is
  large, so only large effects are ruled out.

# Final conclusion

On steady faults, free kernel interfaces (PSI, per-netns snmp, `ss`) localise as well as eBPF. On sub-second
transients, eBPF is clearly better, confirmed by a pre-registered test. For these faults, eBPF's value lies in
temporal resolution, not in access to otherwise unavailable state. Counters are nearly free; for
fine resolution, eBPF was cheaper than 1 s polling. The paper is in `paper/` (build: `tectonic -X compile main.tex`).
