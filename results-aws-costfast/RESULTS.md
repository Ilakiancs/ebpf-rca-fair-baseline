# Cost of 100 ms socket polling against CO-RE eBPF across pods and traffic (Block S): results

Plan: `PREREG.md` in this folder (commit 5a0136d, pushed to the public repository before the node was
launched). Analysis: `analysis/costfast.py` from that commit, unchanged. Outputs: `tests.csv` (S1–S3),
`cost_by_cell.csv` (D1), `ratio.csv` (D2), `crossover.csv` (D3), `ms_per_pod_poll.csv` (D4),
`ebpf_events.csv` (D5), `cells.csv` (D6), and `paper/tables/costfast.tex`.

Reproduce with:

```
python3 analysis/costfast.py results-aws-costfast --tex paper/tables/costfast.tex
```

## Setup as run

As registered:

- **Node.** One `c6i.2xlarge` (8 vCPU, 15 GiB usable, kernel 7.0.0-1021-aws) in ap-south-1, single-node
  k3s v1.37.3 with `max-pods=500`, Online Boutique v0.10.7 with 30 users, and a fortio echo server
  (`node.txt`).
- **Hash tables.** `tcp_child_ehash_entries=1024` was set at 11:39:28 UTC, one second before the oldest
  pod in `default` was created (11:39:29, `node.txt`). The host table had 131,072 entries. Every
  `run.json` records `child_ehash`: 1024.
- **Runs.** 4 idle-pod levels (0, 100, 200, 400) × 3 load levels (0, 8,000, 32,000 requests per second)
  × 3 modes (`ebpf_core1`, `sockdiag1`, `sockdiag01`) × 3 repeats = 108 runs of 60 s, in the registered
  seeded order. Started 11:41:56 UTC and finished 14:17:43 UTC. All 108 runs are valid and analysed.

## Pre-registered tests

One-sided Welch t-tests on run costs (3 + 3 runs per cell), Holm-corrected over S1–S3. Cost is CPU in %
of one core (collector, parent and BPF program run time).

| Test | Cell | Hypothesis | Means (% core) | Holm p | Result |
| --- | --- | --- | --- | --- | --- |
| S1 | 200 idle pods (214 pods), no extra load | CO-RE eBPF < 100 ms poller | 1.82 vs 10.27 | 9.4e-6 | holds |
| S2 | 200 idle pods, 32,000 req/s | CO-RE eBPF < 100 ms poller | 7.04 vs 11.89 | 5.5e-7 | holds |
| S3 | 0 idle pods (14 pods), 32,000 req/s | 100 ms poller < CO-RE eBPF | 0.96 vs 5.84 | 1.6e-5 | holds |

Under the interpretation fixed in advance, S1 and S3 both hold, so: **for transients, eBPF and 100 ms
active-only polling carry the same signal, and which is cheaper depends on the node; eBPF on nodes with
many pods and moderate traffic, polling on nodes with few pods and heavy traffic.** S2 holding means the
eBPF advantage at about 200 pods survived the heaviest traffic tested.

## Reported without a directional hypothesis

**D1, D2. Cost per cell** (mean % of one core over 3 runs; ratio of geometric means with 95% interval):

| Pods | Req/s | eBPF 1 s | sock_diag 1 s | sock_diag 100 ms | 100 ms / eBPF |
| ---: | ---: | ---: | ---: | ---: | --- |
| 13–14 | 0 | 0.78 | 0.08 | 0.76 | 0.97 [0.95, 1.00] |
| 14 | 8,000 | 2.29 | 0.08 | 0.86 | 0.38 [0.35, 0.41] |
| 14 | 32,000 | 5.84 | 0.10 | 0.96 | 0.16 [0.16, 0.17] |
| 113–114 | 0 | 1.31 | 0.55 | 5.43 | 4.15 [3.89, 4.43] |
| 114 | 8,000 | 2.85 | 0.58 | 5.74 | 2.02 [1.98, 2.06] |
| 114 | 32,000 | 6.46 | 0.64 | 6.35 | 0.98 [0.96, 1.01] |
| 213–214 | 0 | 1.82 | 1.10 | 10.27 | 5.63 [5.55, 5.72] |
| 214 | 8,000 | 3.45 | 1.09 | 10.76 | 3.11 [3.06, 3.17] |
| 214 | 32,000 | 7.04 | 1.20 | 11.89 | 1.69 [1.65, 1.73] |
| 413–414 | 0 | 2.93 | 1.99 | 20.23 | 6.90 [6.74, 7.06] |
| 414 | 8,000 | 4.59 | 2.17 | 21.16 | 4.61 [4.53, 4.70] |
| 414 | 32,000 | 8.21 | 2.42 | 23.67 | 2.88 [2.83, 2.94] |

Run-to-run SDs were at most 0.2 points of a core. The eBPF collector's cost also grew with pods (0.78 to
2.93% without extra load), from its per-tick mapping of cgroups and namespaces to pods.

**D3. Crossover.** The 100 ms poller and the CO-RE collector cost the same at about 16 pods [15.3, 16.9]
without extra load, 48 pods [47.6, 49.2] at 8,000 requests per second, and 114 pods [113.0, 114.9] at
32,000 (bootstrap 95% intervals; defined in every resample). Below these pod counts polling is cheaper.

**D4. Poller cost per pod per poll.** 0.048–0.068 ms for both pollers in every cell, rising slightly with
traffic. The 100 ms poller at 214 pods without extra load cost 10.3% of a core, against the 13.4%
the paper extrapolated from five- and seven-pod nodes: the extrapolation overstated the cost by about a
quarter, but its direction was right.

**D5. eBPF events.** The CO-RE collector handled 51, 102 and 215 thousand BPF events per second at the
three load levels, at 208, 257 and 285 ns per event; BPF program run time alone was 1.0, 2.6 and 6.1% of
a core. Most of its extra cost under traffic is in-kernel program time.

**D6. Cells.** The poller saw 92 established sockets in pod namespaces without extra load and 156 with
it, at every idle-pod level: the idle pods held no sockets, as stated in the known limits. Node CPU use
rose from 3% (14 pods, no load) to 45% (414 pods, 32,000 requests per second).

## Deviations from the plan

- `prep.txt` was written in a manual preparation step rather than by the runner. Its time stamp
  (11:39:28 UTC) is one second before the oldest pod (`node.txt`), and every run records the setting.
- The 10 s check of each mode before the block was run and, as registered, not kept.
- During the block, the operator's public IP changed and the monitoring SSH connection dropped for
  part of the block. The runner on the node was unaffected; the SSH rule was replaced by a /32 rule for the
  new address and removed at teardown.

## Limits

As stated in advance: idle `pause` pods hold no sockets, which favours polling, since real pods' dumps
are larger; the extra traffic is synthetic keep-alive HTTP concentrated in two pods; one node type; each
mode ran alone; and both collectors are our implementations. A poller that skipped namespaces without
traffic would move the crossovers up; an eBPF collector without per-tick pod mapping would move them
down.
