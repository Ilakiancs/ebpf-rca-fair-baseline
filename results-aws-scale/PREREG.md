# Cost-scaling test: pre-registration

Written 2026-12-07, before the test node was launched and before any run. The analysis
(`analysis/scaling.py`) is committed with this file.

Registered on OSF at 2026-12-07 07:24:04 UTC, before the test node was launched:
<https://osf.io/krxqt> (DOI [10.17605/OSF.IO/KRXQT](https://doi.org/10.17605/OSF.IO/KRXQT)).

## Question

Cost experiment 2 (`results-overhead2/`) measured each collector at two pod counts, 12 and 92, on the
arm64 VM. Per-pod cost was estimated from those two points only. This test asks two things on native x86
hardware, over a wider range of pod counts:

- how each source's cost grows with the number of pods on a node;
- above how many pods the cheapest polling source (sock_diag every 5 s) costs more than the CO-RE eBPF
  collector.

## Design

- **Node.** One `c6i.2xlarge` (8 vCPU, 16 GiB, Ubuntu 24.04, kernel 7.0) in ap-south-1.
  - It runs a single-node k3s v1.37.3 server with `max-pods=500`.
  - This is the largest node the account's 8-vCPU quota allows. A request for a higher quota was declined.
- **Workload.**
  - **Application.** Online Boutique v0.10.7 with 30 Locust users, as in every other experiment.
  - **Idle pods.** 0, 100, 200 or 400 extra idle pods (`pause` containers).
- **Modes.** The eight modes of cost experiment 2, each run alone by `collector/overhead_load.py`:
  `none`, `counters`, `ss5`, `ss1`, `sockdiag5`, `sockdiag1`, `ebpf` (bpftrace), `ebpf_core`.
- **Schedule.** `scripts/run_overhead2.sh` with `IDLE_LEVELS="0 100 200 400" REPEATS=3 DUR=60`.
  - Within each repeat, the pod counts run in random order, and within each pod count the modes run in
    random order.
  - Runs last 60 s with a 10 s settle, for 96 runs in total.
- **Measurement.** `kernel.bpf_stats_enabled=1` throughout. The outcome is the same as in experiment 2:
  total source CPU in % of one core, including BPF program run time.

## Hypotheses and tests (fixed now)

Each mode's cost is regressed on the number of idle pods by ordinary least squares, over all its runs.

| | Hypothesis | Test |
| --- | --- | --- |
| H1 | The per-pod cost (slope) of `sockdiag1` is larger than that of `ebpf_core` | One-sided test of the interaction term in `cost ~ pods * mode`, fitted to the two modes |
| H2 | The same for `sockdiag5` against `ebpf_core` | As H1 |

H1 and H2 are Holm-corrected, α = 0.05.

## Reported without a directional hypothesis

- **Q1.** The slope and intercept of every mode, with 95% CIs.
- **Q2.** The crossover pod count at which `sockdiag5` costs as much as `ebpf_core`, from the two fitted
  lines. The 95% interval comes from a bootstrap that resamples runs within each mode and pod count.
  - If the slopes do not differ, the crossover is reported as undefined.
- **Q3.** Whether the per-pod costs agree with cost experiment 2's estimates, measured on the arm64 VM
  from 12 vs. 92 pods:
  - `sockdiag1` 0.10, `sockdiag5` 0.022 and `ebpf_core` 0.004 (% of a core per pod).

## Known limits, stated in advance

- Idle pods add namespaces, cgroups and pause processes, but no sockets or traffic. The slopes are fixed
  per-pod cost, not cost under per-pod load.
- A k3s node with 400 pods is beyond the default limit of 110 pods per node. It is a stress point, not a
  typical production density.
- There is one node and one instance type. Absolute values are specific to this hardware.
