# Traffic-rate and hash-table test: results

Plan: `PREREG.md` in this folder (commit 7f8e9a0, pushed to the public repository before the first run).
Analysis: `analysis/traffic.py`, unchanged since that commit. Outputs: `slopes.csv` (Q1), `tests.csv`
(H1–H3), `crossover.csv` (Q2), `ns_per_event.csv` (Q3), `cost_by_level.csv`, `ehash.csv` (Part B) and
`paper/tables/traffic.tex`.

Reproduce with:

```
python3 analysis/traffic.py results-aws-traffic --tex paper/tables/traffic.tex
```

## Setup as run

As registered (`node.txt`):

- **Node.** One `c6i.2xlarge` (8 vCPU, 15 GiB usable, kernel 7.0.0-1021-aws), k3s v1.37.3, `max-pods`
  500. The host TCP established hash table had 131,072 entries; `tcp_child_ehash_entries` defaulted to 0.
- **Part A.** Online Boutique v0.10.7 with 30 Locust users, plus a fortio keep-alive HTTP load over 32
  connections at 0, 2,000, 8,000 or 32,000 requests per second (13 pods at 0, 14 otherwise). 8 modes × 4
  levels × 3 repeats of 60 s: 96 runs.
- **Part B.** The same application with 200 idle pods (213 pods), no fortio load, six phases alternating
  shared (`=0`) and per-namespace (`=1024`) tables, all pods recreated at each switch, `sockdiag5` and
  `sockdiag1` once each per phase: 12 runs.
- Started 14:35:26 UTC and finished 16:58:20 UTC on 2026-12-08. 96 of 96 and 12 of 12 runs completed.

## Registered hypotheses (Holm-corrected)

| | Hypothesis | Estimate | p | Holm p | Holds |
| --- | --- | --- | --- | --- | --- |
| H1 | CO-RE cost grows with the event rate | slope 0.0302 % of a core per kevent/s | 2.1e-22 | 6.3e-22 | yes |
| H2 | At 32,000 req/s, CO-RE < sock_diag at 1 s | −1.82 percentage points (5.92 vs 7.74) | 5.0e-8 | 5.0e-8 | yes |
| H3 | Per-namespace tables lower the poller's ms per pod per poll | ratio 0.0092 [0.0088, 0.0097] | 1.2e-18 | 2.3e-18 | yes |

Interpretation as fixed in the plan: H2 holds, so the cost claim stands for the traffic tested; H3 holds,
so the shared hash table is confirmed as the cause of the poller's per-pod cost, and the paper states the
mechanism.

## Part A: cost against traffic (% of one core)

The event rate of a level is the mean BPF program run count per second of the CO-RE runs at that level:
22.0, 35.8, 72.9 and 192.8 thousand events per second. Context switches rose from 13.8k to 82.2k per
second, and node utilisation (`none` runs) from 2.7% to 30.3%.

| Mode | 0 req/s (22k ev/s) | 2,000 (36k) | 8,000 (73k) | 32,000 (193k) | Intercept | Slope per kev/s [95% CI] |
| --- | --- | --- | --- | --- | --- | --- |
| counters, 5 s | 0.05 | 0.05 | 0.05 | 0.06 | 0.0457 | 0.0001 [0.0000, 0.0001] |
| `ss`, 5 s | 1.73 | 1.90 | 1.95 | 2.11 | 1.77 | 0.0019 [0.0013, 0.0025] |
| `ss`, 1 s | 8.60 | 9.50 | 9.74 | 10.63 | 8.82 | 0.0098 [0.0067, 0.0130] |
| sock_diag, 5 s | 1.37 | 1.48 | 1.52 | 1.64 | 1.4 | 0.0013 [0.0009, 0.0017] |
| sock_diag, 1 s | 6.45 | 6.99 | 7.17 | 7.74 | 6.58 | 0.0063 [0.0044, 0.0082] |
| eBPF, bpftrace | 0.62 | 1.11 | 2.28 | 6.32 | -0.108 | 0.0333 [0.0329, 0.0337] |
| eBPF, CO-RE | 0.77 | 1.19 | 2.29 | 5.92 | 0.105 | 0.0302 [0.0300, 0.0303] |

- **Q2, crossovers** (from the fitted lines; bootstrap 95% intervals over 5,000 resamples, all defined):
  - CO-RE versus sock_diag at 1 s: 271k events/s [270k, 273k], beyond the tested range.
  - CO-RE versus sock_diag at 5 s: 44.9k events/s [44.5k, 45.2k]; above it, 5 s polling was cheaper.
  - The intervals reflect run-to-run noise only, not error in extrapolating the lines.
- **Q3, BPF run time per event:** CO-RE 266 ns [251, 281], bpftrace 285 ns [265, 305], against 0.9 µs for
  bpftrace on the arm64 VM in the first cost experiment.
- The pollers' cost also rose with traffic, by about 20% from the lowest to the highest level. Part of this
  is contention: node utilisation rose tenfold.

## Part B: shared versus per-namespace hash tables

| Table | Mode | Runs | ms per pod per poll | Poller CPU (% of a core) | Polls in 60 s |
| --- | --- | --- | --- | --- | --- |
| shared | sock_diag, 5 s | 3 | 4.96 | 22.5 | 13 |
| shared | sock_diag, 1 s | 3 | 4.95 | 100.0 | 57 |
| per-namespace | sock_diag, 5 s | 3 | 0.045 | 0.21 | 13 |
| per-namespace | sock_diag, 1 s | 3 | 0.047 | 1.02 | 61 |

With shared tables the poller reproduced the scaling test at +200 idle pods (22.4% and 100.0% of a core).
Per-namespace tables cut its cost about 100-fold, and the 1 s poller kept its interval.

## Exploratory, not registered

- The CO-RE collector does not dump sockets, so the table setting does not affect it. In the scaling test
  it cost 1.92% of a core with 212 pods, about twice the 1 s poller with per-namespace tables here. The two
  numbers come from different nodes and days.

## Deviations from the plan

- **Smoke test.** Before the main run, a shortened run of both parts checked the runner on the same node
  (`QPS_LEVELS=8000`, one repeat, modes `ebpf_core` and `sockdiag1`, 15 s runs, 20 idle pods, one `child`
  phase). Its results stayed on the node and were deleted with it;
  none are used.
- **Runner fix.** The smoke test showed two problems in `run_traffic.sh`: Part A did not reset the table
  setting left by an earlier Part B, and the dmesg line in `node.txt` failed under `pipefail`. Both were
  fixed (commit 7aa5c3f) and the fixed script was copied to the node before the main run; the commit was
  made 10 s after the run started. The analysis and the design did not change.
- **Pod recreation.** After the smoke test's Part B, the application pods had been created with
  per-namespace tables. They were recreated by hand with the setting at 0 before the main run.
