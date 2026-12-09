# Cost of 100 ms socket polling against CO-RE eBPF across pods and traffic (Block S): pre-registration

Written 2026-12-09, before the node was launched and before any run. The runner
(`scripts/aws/run_costfast.sh`), the two new modes of `collector/overhead_load.py` (`sockdiag01`,
`ebpf_core1`) and the analysis (`analysis/costfast.py`) are committed with this file, and the commit is
pushed to the public repository before the first run. The analysis was checked once on synthetic run
files to make sure it runs; no Block S data existed then.

## Why

Block Q (`results-aws-active/`) found that a sock_diag poller reading only sockets with new data every
100 ms localised delay bursts as well as eBPF in 1 s windows. Paper v1.4.0 therefore says that eBPF's
remaining advantage on transients is cost: polling every 100 ms "would cost several times as much CPU as
eBPF on a node with a few hundred pods". That number is extrapolated linearly from nodes with five and
seven pods (0.063 ms per pod per poll, about 13% of a core at 212 pods, against 1.9% for the CO-RE
collector at 30 users). Two things make the extrapolation doubtful:

- **Traffic.** eBPF pays per event. In the traffic test (`results-aws-traffic/`), the CO-RE collector
  cost 5.9% of a core at 32,000 requests per second on 14 pods, three times its cost without the extra
  load.
- **Pods.** With per-namespace hash tables the poller pays per pod, about 0.05 ms per poll, so on a
  small node a 100 ms poller should cost under 1% of a core, less than eBPF under heavy traffic.

So whether eBPF is cheaper than the polling needed to match it depends on both pods and traffic. This
block measures both, on one node, with the modes that Block Q compared.

## Design

- **Node.** One `c6i.2xlarge` (8 vCPU, 16 GiB, Ubuntu 24.04, kernel 7.0 AWS) in ap-south-1, single-node k3s
  v1.37.3 with `max-pods=500`, as in the scaling and traffic tests.
- **Hash tables.** `net.ipv4.tcp_child_ehash_entries=1024` is set before any pod is created (the runner
  recreates every pod if some exist), so every pod namespace has its own table, as in Blocks P and Q. The
  runner checks the setting before every run and records it in `run.json`.
- **Workload.** Online Boutique v0.10.7 with 30 Locust users and a fortio echo server (13 pods), plus
  - **idle pods** (`pause`): 0, 100, 200 or 400, giving about 14, 114, 214 and 414 pods;
  - **extra HTTP load** inside the cluster: a fortio client sends keep-alive requests to the echo server
    over 32 connections at 0, 8,000 or 32,000 requests per second (the client adds one pod when on).
- **Modes**, each run alone by `collector/overhead_load.py`, as in the earlier cost tests:
  - `ebpf_core1`: the CO-RE collector with 1 s ticks, as `collector2.py` runs it on AWS, with its
    per-tick mapping of cgroups and namespaces to pods;
  - `sockdiag1`: the sock_diag poller every 1 s;
  - `sockdiag01`: the same poller every 100 ms, as in Blocks P and Q. Since Block Q the poller computes
    the all-sockets and active-only values in the same pass, so this is the cost of either.
  Every poll covers every pod, idle pods included, and the parent parses every poll's output.
- **Schedule.** 3 repeats. Within a repeat, the pod levels run in random order; within a pod level, the
  load levels; within a load level, the modes (seeded shuffles). Runs last 60 s after a 10 s settle, with
  30 s after each change of pods or load. 4 × 3 × 3 × 3 = 108 runs. Before the block, each mode runs once for 10 s on the
  node to check that it works; these checks are not kept.
- **Outcome.** Collector CPU in % of one core: user and system time of the collector and its parent
  (which parses its output), plus the run time of the BPF programs (`kernel.bpf_stats_enabled=1`), over
  the measured window. Node CPU use, context switches, and the established TCP sockets in the pod
  namespaces (counted after each run) are recorded.

## Hypotheses and tests (fixed now)

One-sided Welch t-tests on the run costs (3 + 3 runs per cell), Holm-corrected over S1–S3, α = 0.05.

| | Hypothesis | Cell |
| --- | --- | --- |
| S1 | The CO-RE collector costs less than the 100 ms poller | 200 idle pods (about 214 pods), no extra load |
| S2 | The CO-RE collector costs less than the 100 ms poller | 200 idle pods, 32,000 requests per second |
| S3 | The 100 ms poller costs less than the CO-RE collector | 0 idle pods (14 pods), 32,000 requests per second |

S1 is the setting of the paper's extrapolation. S2 adds the heaviest traffic. S3 states the expected
reverse on a small, busy node.

## Reported without a directional hypothesis

- **D1.** Mean and SD of each mode's cost in every cell.
- **D2.** The ratio of the 100 ms poller's cost to the CO-RE collector's per cell (geometric means), with
  a 95% interval from a Welch interval on the log costs.
- **D3.** Per load level, the pod count at which the 100 ms poller costs as much as the CO-RE collector,
  from OLS lines of cost on pods for each mode, with a bootstrap 95% interval (runs resampled within mode
  and cell, 5,000 resamples); undefined if the lines do not meet at a positive pod count.
- **D4.** Each poller's CPU time per pod per poll in every cell, and the 100 ms poller's measured cost at
  200 idle pods without extra load against the paper's extrapolation (13.4% at 212 pods).
- **D5.** The CO-RE collector's BPF events per second and run time per event per load level.
- **D6.** Pods, established sockets in pod namespaces, node CPU use and context switches per cell.

## Interpretation, fixed in advance

- **S1 holds.** At a few hundred mostly idle pods, eBPF is cheaper than 100 ms polling, as the paper says;
  D2 replaces the extrapolated "several times" with the measured ratio. **S1 fails:** the paper withdraws
  the claim that 100 ms polling would cost more than eBPF at a few hundred pods.
- **S2 holds.** The claim survives the heaviest traffic tested at that pod count. **S2 fails:** it holds
  only below some traffic level, and the paper says so with D3.
- **S3 holds.** On a small node with heavy traffic, 100 ms polling is the cheaper way to match eBPF. The
  paper then says that eBPF's cost advantage on transients depends on pods per node and on traffic, and
  gives the crossovers of D3. **S3 fails:** eBPF was not shown to cost more even there.
- If S1 and S3 both hold, the paper's conclusion becomes: for transients, eBPF and 100 ms active-only
  polling carry the same signal, and which is cheaper depends on the node; eBPF on nodes with many
  pods and moderate traffic, polling on nodes with few pods and heavy traffic.

## Known limits, stated in advance

- Idle `pause` pods have no sockets, so each one costs the poller as little as a pod can. Real pods hold
  connections, and a dump of a busier namespace costs more. This favours polling; the established
  sockets per cell (D6) show how many the poller saw.
- The extra traffic is synthetic HTTP with keep-alive over 32 connections, concentrated in two pods. Its
  mix of segments, wake-ups and context switches differs from a real application's.
- One node of one type, and one run of each mode at a time; the cost of running eBPF and polling together
  is not measured.
- The poller and the CO-RE collector are our implementations. A different poller (for example one that
  dumps only the namespaces of pods with traffic) or eBPF collector could change the costs.
