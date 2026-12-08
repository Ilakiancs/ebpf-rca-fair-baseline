# Traffic-rate and hash-table test: pre-registration

Written 2026-12-08, before the test node was launched and before any run. The runner
(`scripts/aws/run_traffic.sh`) and the analysis (`analysis/traffic.py`) are committed with this file, and
the commit is pushed to the public repository before the first run.

## Why

The cost-scaling test (`results-aws-scale/`) changed the number of pods at a fixed load of 30 users. Two
questions were left open.

- **Traffic.** Socket polling pays per pod, but eBPF pays per event: its programs run on every received
  TCP segment and every context switch. The paper's claim that eBPF is cheaper than the polling needed
  to match its resolution has not been tested at high traffic.
- **Hash table.** In the scaling test the sock_diag poller spent 4.9–5.1 ms of CPU time per pod per
  poll, even for idle pods with no sockets. The paper names a candidate cause, unverified: network
  namespaces share the host's TCP hash table (`net.ipv4.tcp_child_ehash_entries=0`, the default), and a
  dump for one namespace walks the whole table.

## Design

- **Node.** One `c6i.2xlarge` (8 vCPU, 16 GiB, Ubuntu 24.04, kernel 7.0 AWS) in ap-south-1, single-node k3s
  v1.37.3 with `max-pods=500`, as in the scaling test.
- **Collection modes.** The eight modes of the cost experiments, each run alone by
  `collector/overhead_load.py`: `none`, `counters`, `ss5`, `ss1`, `sockdiag5`, `sockdiag1`, `ebpf`
  (bpftrace), `ebpf_core`. `kernel.bpf_stats_enabled=1` throughout.
- **Outcome.** Total source CPU in % of one core, including BPF program run time, as before.

### Part A: traffic

- **Workload.** Online Boutique v0.10.7 with 30 Locust users, plus an HTTP load inside the cluster: a
  fortio client sends keep-alive requests to a fortio server over 32 connections, at 0, 2,000, 8,000 or
  32,000 requests per second. With no idle pods there are 14 pods (12 application, 2 fortio; 13 at 0
  requests per second, when the fortio client is removed), close to the pod count at which polling is
  cheapest.
- **Schedule.** 3 repeats. Within a repeat, the load levels run in random order, and within a level the
  modes run in random order. Runs last 60 s after a 10 s settle, with 30 s after each change of level:
  96 runs.
- **Event rate.** The x-axis is the measured event rate of each level: the mean BPF program run count per
  second of the `ebpf_core` runs at that level, in thousands of events per second. Context switches per
  second (`/proc/stat`) are recorded for every run.

### Part B: hash table

- **Workload.** The same application, no fortio load, and 200 idle pods (`pause`).
- **Conditions.** `shared` (`tcp_child_ehash_entries=0`) and `child` (`=1024`, one table per new
  namespace). The setting applies only to namespaces created after it is set, so every pod is recreated
  at each switch.
- **Schedule.** Six phases alternating shared, child, shared, child, shared, child. In each phase,
  `sockdiag5` and `sockdiag1` run once each in random order, for 60 s: 12 runs.
- **Outcome.** The poller's kernel and user CPU time per pod per poll, in ms.

## Hypotheses and tests (fixed now)

| | Hypothesis | Test |
| --- | --- | --- |
| H1 | The CO-RE collector's cost grows with the event rate | OLS cost ~ event rate over its 12 runs; one-sided t-test, slope > 0 |
| H2 | At 32,000 requests per second the CO-RE collector still costs less than the 1 s sock_diag poller | One-sided Welch t-test on the 3 + 3 run costs at that level |
| H3 | Per-namespace hash tables lower the poller's cost per pod per poll | OLS log(ms per pod per poll) ~ table + mode over the 12 Part B runs; one-sided t-test of the table coefficient < 0 |

H1–H3 are Holm-corrected, α = 0.05.

## Reported without a directional hypothesis

- **Q1.** For every mode, the slope (% of a core per 1,000 events/s) and the intercept, with 95% CIs.
- **Q2.** The event rates at which the CO-RE collector costs as much as the sock_diag poller at 1 s and
  at 5 s. They come from the fitted lines, with bootstrap 95% intervals (runs resampled within mode and
  level, 5,000 resamples). If the lines do not cross at a positive rate, the crossover is undefined.
- **Q3.** BPF run time per event of the CO-RE collector and of bpftrace, mean and 95% CI, against the
  0.9 µs per event of the first cost experiment (bpftrace on the arm64 VM).
- **Part B.** The ratio of geometric means (child / shared), with 95% CI, and the mean ms per pod per
  poll in each condition.

## Interpretation, fixed in advance

- **H2 holds.** The paper's cost claim stands for the traffic tested: even at the highest rate, CO-RE
  eBPF is cheaper than 1 s polling at the pod count where polling is cheapest.
- **H2 fails.** The claim is restricted to event rates below the Q2 crossover, and the paper says so.
- **Combined with the scaling test.** The CO-RE collector's cost will be compared with the poller's
  across both axes (events/s from this test, pods from the scaling test). This combination is
  exploratory, because the two tests ran on different nodes at different times.
- **H3 holds.** The shared table is confirmed as the cause of the per-pod cost, and the paper states the
  mechanism.
- **H3 fails.** The cause stays open, and the paper says so.

## Known limits, stated in advance

- The extra traffic is synthetic HTTP with keep-alive. Its mix of segments, wake-ups and context switches
  differs from a real application's, so the slopes are per event of this mix.
- Higher traffic also raises CPU contention on the node, which can raise every collector's CPU time a
  little. The `none` mode and node utilisation are recorded to show it.
- There is one node of one type, as in the scaling test.
- `tcp_child_ehash_entries` changes only the established-socket table. Other node-wide structures are
  unchanged, so H3 can fail even if table walking explains part of the cost.
