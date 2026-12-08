# Cost-scaling test: results

Plan: `PREREG.md` in this folder (commit 00bac48; registered on OSF at 2026-12-07 07:24:04 UTC,
<https://osf.io/krxqt> (DOI [10.17605/OSF.IO/KRXQT](https://doi.org/10.17605/OSF.IO/KRXQT)), before the node was launched). Analysis: `analysis/scaling.py`, unchanged since
that commit. Outputs: `slopes.csv` (Q1), `tests.csv` (H1, H2), `crossover.csv` (Q2) and
`paper/tables/scaling.tex`. The exploratory checks below come from `analysis/scaling_explore.py`
(`explore.csv`, `sockdiag_polls.csv`), which was written after the data were in.

Reproduce with:

```
python3 analysis/scaling.py results-aws-scale --tex paper/tables/scaling.tex
python3 analysis/scaling_explore.py results-aws-scale results-overhead2
```

## Setup as run

As registered (`node.txt`):

- **Node.** One `c6i.2xlarge` (8 vCPU, 15 GiB usable, kernel 7.0.0-1021-aws), k3s v1.37.3, `max-pods`
  500, pod CIDR /22.
- **Workload.** Online Boutique v0.10.7 with 30 Locust users (12 application pods), plus 0, 100, 200 or
  400 idle pods.
- **Schedule.** 8 modes × 4 pod counts × 3 repeats of 60 s, in random order within each repeat.
  - Started 11:04:55 UTC and finished 13:10:22 UTC.
  - 96 of 96 runs completed, with no request errors and no deviations from the plan.

## Q1: cost per mode (% of one core)

The slope is per idle pod and comes from OLS over the 12 runs of each mode.

| Mode | 0 | +100 | +200 | +400 | Intercept | Slope [95% CI] |
| --- | --- | --- | --- | --- | --- | --- |
| counters, 5 s | 0.04 | 0.35 | 0.74 | 1.26 | 0.06 | 0.0031 [0.0029, 0.0033] |
| `ss`, 5 s | 1.63 | 14.77 | 28.18 | 55.88 | 1.35 | 0.136 [0.134, 0.137] |
| `ss`, 1 s | 8.12 | 73.84 | 100.85 | 102.61 | 34.1 | 0.213 [0.110, 0.316] |
| sock_diag, 5 s | 1.27 | 11.82 | 22.39 | 43.86 | 1.19 | 0.1065 [0.1060, 0.1070] |
| sock_diag, 1 s | 5.97 | 55.61 | 100.00 | 99.99 | 25.8 | 0.226 [0.132, 0.320] |
| eBPF, bpftrace | 0.70 | 1.24 | 1.58 | 2.56 | 0.72 | 0.0046 [0.0042, 0.0049] |
| eBPF, CO-RE | 0.82 | 1.37 | 1.92 | 3.03 | 0.82 | 0.0055 [0.0054, 0.0056] |

## Registered tests (Holm over H1 and H2, α = 0.05)

| | Hypothesis | Slope difference (% of a core per pod) | t | p (Holm) | Outcome |
| --- | --- | --- | --- | --- | --- |
| H1 | slope of `sockdiag1` > slope of `ebpf_core` | 0.221 | 5.24 | 2.0e-5 | **confirmed** |
| H2 | slope of `sockdiag5` > slope of `ebpf_core` | 0.101 | 456 | 1.2e-41 | **confirmed** |

## Q2: crossover

From the two fitted lines, `sockdiag5` and `ebpf_core` cost the same at −3.7 idle pods (bootstrap 95%
interval [−4.1, −3.3]). That is about 8 pods on the node, fewer than the application alone.

- The 5 s poller already cost more than the CO-RE collector at every pod count tested:
  - 1.27 vs. 0.82 with the application alone (1.5 times);
  - 43.9 vs. 3.0 at +400 pods (14.5 times).
- In cost experiment 2 on the arm64 VM, the 5 s poller cost 0.36 times the CO-RE collector with 12 pods.
  That lead does not carry over to this node.

## Q3: agreement with cost experiment 2

The table compares per-pod cost (% of a core per pod).

| Mode | Experiment 2 (arm64 VM, 12 vs. 92 pods) | This test, OLS slope | This test, 0 to +100 pods |
| --- | --- | --- | --- |
| sock_diag, 1 s | 0.10 | 0.226 | 0.496 |
| sock_diag, 5 s | 0.022 | 0.107 | 0.106 |
| eBPF, CO-RE | 0.004 | 0.0055 | 0.0055 |

They do not agree for polling. Before saturation, the poller's per-pod cost on this node was about five
times the VM estimate. The CO-RE collector's was about 1.4 times. The ordering is the same, and the gap
is wider.

## Exploratory (not registered)

- **The 1 s pollers saturate one core.**
  - **Cost.** `sockdiag1` and `ss1` reached 100–103% of a core from +200 pods: each is a single thread
    that cannot finish a cycle in 1 s.
  - **Poll rate.** `sockdiag1` completed 61 polls per 60 s run up to +100 pods, 57–58 at +200 and 29 at
    +400, so it actually polled every 2 s (`sockdiag_polls.csv`).
  - **Effect on the slopes.** The registered linear slopes for the 1 s pollers are therefore
    underestimates; their intercepts (26 and 34) absorb the curvature. Between 0 and +100 pods, before
    saturation, the slopes were 0.50 (`sockdiag1`) and 0.66 (`ss1`).
  - **Consequence.** A 1 s poller on a node with a few hundred pods either takes a whole core or stops
    meeting its interval.
- **Where the poller's time goes.**
  - **Kernel time.** 99.8–100% of the sock_diag poller's CPU was kernel time.
  - **Cost per dump.** It was almost constant at 4.9–5.1 ms per pod per poll at every pod count, both at
    1 s and 5 s, against 1.1–1.6 ms on the arm64 VM.
  - **What this implies.** Each dump costs a fixed amount per namespace that does not depend on how many
    sockets the namespace holds: idle pods hold none. This is consistent with the dump walking
    node-wide socket tables once per namespace, so that cost depends on the node rather than the pod.
  - **Not isolated.** We did not isolate which structure or hardware difference makes the dump 3–4.5 times
    slower here.
  - **Later confirmed.** The pre-registered follow-up in `results-aws-traffic/` showed that the shared TCP
    hash table is the cause: with `net.ipv4.tcp_child_ehash_entries=1024` the cost fell from 4.95 to
    0.047 ms per pod per poll at 213 pods (see its `RESULTS.md`).
- **Node utilisation (8 vCPU), relative to no collection.**
  - The 1 s pollers added 13–14 percentage points at +200 and +400 pods, about one of the eight cores.
  - `sockdiag5` added 6.0 points at +400.
  - Both eBPF collectors added at most 0.9 points at any pod count.
- **Frontend latency.**
  - Median latency changed by at most 0.6 ms for any mode and pod count.
  - p99 varied between −12 and +6 ms with no consistent sign.
  - With three 60 s runs per cell, the test can rule out only large effects on the application.

## Limits

These are as stated in the plan:

- **Fixed per-pod cost only.** Idle pods add namespaces, cgroups and pause processes but no sockets or
  traffic, so the slopes are fixed per-pod cost.
- **Density.** 400 extra pods is a stress point beyond k3s's default of 110 pods per node.
- **Hardware.** There is one node of one type. The absolute values, and the size of the gap to the arm64
  VM, are specific to this hardware.
