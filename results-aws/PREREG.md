# Multi-node replication and new faults: pre-registration

Written 2026-12-07, before the first run of any block below. Two short smoke runs (30 s phases, one
victim per node, `results-smoke/`) were used only to check that the scripts work. Their numbers are
not part of the results. The analysis code (`analysis/aws.py`) is fixed in the same commit as this file.

## Why

All earlier results came from one application on one single-node arm64 VM, where the x86 images ran
under emulation. This experiment asks three things:

- Do the paper's conclusions hold on a real multi-node x86 cluster, where calls between the victims
  cross the network? (Block R)
- Do they hold when the load is not stationary? (Block N)
- What happens with three fault classes the study did not cover: memory pressure, I/O saturation, and
  a noisy neighbour that is a pod? (Block F)

## Setup

- **Cluster.** k3s v1.37.3+k3s1 on `c6i.xlarge` nodes (4 vCPU, 8 GiB, Ubuntu 24.04, kernel 7.0), in one
  AWS availability zone (ap-south-1).
- **Application.** Online Boutique v0.10.7 with upstream resource limits and 30 Locust users.
- **Placement.** Each deployment is pinned to one node (`scripts/aws/place.sh`). The four victims
  alternate between nodes. The load generator stays on the server node.
- **Node count.** The blocks start with 2 nodes. If the vCPU quota increase arrives before a block
  starts, that block runs with 3 nodes. Every run records the node count (`label.json`, `nodes`).
- **Collectors.** `collector/collector2.py` runs on every node at 1 s ticks.
  - eBPF comes from the CO-RE collector (`collector/core`), which was validated against the bpftrace
    script used in the paper.
  - `ss` is polled every second. The 5 s polling arm keeps only every fifth sample, so it keeps the
    blind spots of 5 s polling.
- **Run timeline.** 90 s baseline, 90 s fault, 15 s tail, 30 s cooldown. The order is a seeded
  shuffle. Runs with a container restart or a moved pod are flagged invalid and redone.

## Blocks

| Block | Faults (levels) | Victims × repeats | Runs |
| --- | --- | --- | --- |
| R | neighbor 1x50, 3x100; delay 50 ms; loss 5%; bdelay 100x0.5, 100x0.25 (7 s period) | 4 × 3 | 72 |
| N | the same, with load generator replicas set to 1–3 at random every 60–180 s | 4 × 2 | 48 |
| F | mem 16 MiB headroom; io 5 MB/s; culprit 2 workers (a pod pinned with the victim) | 4 × 4 | 48 |

The fault levels were chosen from the earlier experiments, before any run here:

- **Neighbour and network faults.** The paper's mild and strong neighbour levels, and its delay, loss
  and burst levels.
- **New-fault levels.** Tuned on one node so that the victim's own pressure signals moved and no
  container restarted.
  - **Throttling was dropped.** Native x86 services use about 0.2% CPU, so a CPU quota cut had no effect.
  - **Memory: page-cache pressure instead of anonymous memory.** An anonymous-memory hog drove memory
    PSI to 0.92–0.999 and restarted the service, so the memory fault uses page-cache pressure under
    `memory.high`.

## Analysis (`analysis/aws.py`)

### Windows and ranking

- **Windows.** The 1 s rows are rebuilt into 5 s windows aligned to the injection time:
  - `*_max_*` metrics take the window maximum.
  - Every other metric takes the window mean.
  - `ss_rtt_*` (the 5 s arm) has one sample per window.

  This matches the 5 s collector of the paper.
- **Ranking.** Scorer v3, unchanged, ranks the victim's service per arm, or per single metric. The
  statistic is the victim's reciprocal rank (RR).
- **Arms.** As in the paper. Block F adds two extended arms:
  - **K+:** K plus `psi_mem_full`, `psi_io_full`, `mem_high_per_s`, `mem_max_per_s`.
  - **E+:** E plus `offcpu_blocked_per_s`, `offcpu_blocked_max_us`, `reclaim_per_s`.
- **The culprit pod.** It is created at injection, so it has no baseline. A baseline-relative scorer
  cannot rank it, and it is left out of the candidate services. Block F therefore measures *victim*
  localisation under a pod-shaped neighbour. Culprit attribution is reported only descriptively:
  - whether the culprit's own CPU use is visible in the A0 metrics of the fault window;
  - which source's signal at the victim's node rises.

### Non-inferiority

"X is not worse than Y" means that the paired RR difference X − Y is above −0.1. It is tested with a
one-sided Wilcoxon signed-rank test of (X − Y + 0.1) > 0. Zero differences are handled with the
zsplit method.

### Primary family (Block R, Holm-corrected over R1–R5, α = 0.05)

| | Contrast | Test | Paper finding it replicates |
| --- | --- | --- | --- |
| R1 | neighbour (both levels, n = 24): K vs. E | K not worse than E | PSI matched eBPF for CPU contention |
| R2 | loss (n = 12): K vs. E | K not worse than E | the retransmit counter matched eBPF for loss |
| R3 | delay (n = 12): S vs. E | S not worse than E | polled RTT matched eBPF for steady delay |
| R4 | bursts (both levels, n = 24): E vs. A0+K+S+S1 (no eBPF, 1 s polling) | E > no-eBPF, one-sided | eBPF won on sub-second bursts |
| R5 | bursts (n = 24): `ebpf_srtt_max_us` vs. `ss1_rtt_max_ms` | eBPF > 1 s polling, one-sided | the same, at the metric level |

### Secondary (reported uncorrected, labelled secondary)

- **N1–N5.** R1–R5 on Block N.
- **F1. Memory (n = 16).** K+ not worse than E+.
- **F2. I/O (n = 16).** K+ not worse than E+.
- **F3. Culprit (n = 16).** K not worse than E.
- **Robustness of R1–R5.** For each contrast:
  - a mixed model RR difference ~ 1 + (1 | victim);
  - leave-one-victim-out Wilcoxon;
  - the same tests on the raw 1 s rows instead of 5 s windows.

### Exploratory

- Tables of AC@1, AC@3 and MRR per fault and arm.
- The RCAEval rankers (`analysis/baselines.py`) on the new data, with 1 s rows. CIRCA and RCD then get
  their assumed sampling interval.

## Interpretation, fixed in advance

- **R1–R3 hold and R4–R5 hold.** The paper's conclusions replicate on multi-node x86. eBPF matters for
  transients, not for steady faults.
- **R1–R3 hold, R4 or R5 fails.** The burst advantage was specific to the VM: emulation jitter or the
  single node. The paper's headline is weakened and says so.
- **Any of R1–R3 fails.** On real hardware eBPF adds information for that steady fault. The paper
  reports it as a limit of its claim.
- **N.** If N differs from R, load changes interact with the source. That is reported as is.
- **F1–F3.** If they hold, the conclusion extends to memory, I/O and pod neighbours. If one fails, it
  names a fault class where eBPF adds information over counters.

## Amendment 1 (2026-12-07 01:07 +0530, after Block R started, before any Block X run)

Adds a second application. No earlier hypothesis, test or block changes.

- **Block X.** Sock Shop (`microservices-demo/microservices-demo`, commit `9dff06f`, the last on master)
  replaces Online Boutique on the same cluster (`scripts/aws/deploy-sockshop.sh`). It runs after
  Blocks R, F and N.
  - **Load.** Its own Locust load test with 10 users runs as the load generator.
  - **Victims.** catalogue (Go), carts (Java), user (Go) and payment (Go), spread across nodes as before.
  - **Faults.** neighbor 3x100, delay 50 ms, loss 5% and bdelay 100x0.5, with 3 repeats: 48 runs.
- **Tests.** X1–X5 are R1–R5 on Block X, except that X1, X4 and X5 cover a single level each
  (n = 12 per test). They are reported as secondary and uncorrected, with the same interpretation as
  R1–R5: a test that holds on R and fails on X marks a claim that does not carry over to a second
  application.
