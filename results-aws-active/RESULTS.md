# Active-only socket polling against eBPF on delay bursts (Block Q): results

Plan: `PREREG.md` in this folder (commit 3cc264d, pushed to the public repository before the cluster
was launched). Analysis: `analysis/activepoll.py` from that commit, unchanged. Outputs: `tests.csv`
(A1–A3, 1 s windows), `tests_w5.csv` (A1–A3, 5 s windows), `tests_secondary.csv` (B1–B3),
`accuracy.csv` and `accuracy_w5.csv` (D1), `poller_cost.csv` (D2), `approx.csv` and `approx_w5.csv` (D3),
`per_victim.csv` and `per_victim_w5.csv` (D4), `baselines.csv` (D5), and `paper/tables/activepoll.tex`.

Reproduce with:

```
python3 analysis/activepoll.py . --tex paper/tables/activepoll.tex
python3 analysis/baselines.py results-aws-active --aws --window 1 --arms E,SD100,SDA100
python3 analysis/activepoll_explore.py .      # exploratory, see the last section
```

## Setup as run

As registered:

- **Cluster.** Two `c6i.xlarge` nodes (4 vCPU, 8 GiB, kernel 7.0.0-1021-aws) in ap-south-1, k3s
  v1.37.3, Online Boutique v0.10.7 with 30 users. `place.sh` spread the eight victims four per node:
  adservice, cartservice, currencyservice and shippingservice on one node (with email, redis-cart and the
  load generator), checkoutservice, paymentservice, productcatalogservice and recommendationservice on the
  other (with the frontend).
- **Hash tables.** `prep_fast.sh` set `tcp_child_ehash_entries=1024` on both nodes at 04:59:37 UTC and
  recreated every pod; all pods started between 04:59:39 and 04:59:41 (`prep.txt`). The host table had
  65,536 entries. Every `label.json` records `child_ehash`: 1024.
- **Runs.** 100 ms delay bursts of 0.5 s and 0.25 s every 7 s for 90 s, 8 victims, 5 repeats, seeded
  random order: 80 runs. Every run injected 13 bursts (`inject.log`). Started 05:04:21 UTC and finished
  10:24:51 UTC on 2026-12-09. 80 of 80 runs valid; no container restarted.
- **Poller.** The sock_diag poller ran every 100 ms on both nodes in every run (2,059–2,060 polls per
  node and run). On the victim, every one of the 206 ticks of every run had the eBPF, `ss`, `sd100` and
  `sda100` values; the 1 s arms (`sd1000`, `sda1000`) were missing in 0–6 ticks per run, where no tenth
  poll fell in the tick.

## Registered hypotheses (1 s windows, Holm over A1–A3)

| | Hypothesis | MRR a | MRR b | Diff | p | Holm p | Mixed model [95% CI] | LOVO max p | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A1 | `sda100` not worse than eBPF by more than 0.1 | 0.48 | 0.46 | +0.02 | 6.0 × 10⁻¹² | 1.8 × 10⁻¹¹ | +0.02 [−0.02, 0.06] | 4.1 × 10⁻¹⁰ | **holds** |
| A2 | `sda100` better than `sd100` | 0.48 | 0.45 | +0.03 | 0.011 | 0.022 | +0.03 [−0.12, 0.17] | 0.066 | **holds** (not robust to victim) |
| A3 | `sda1000` not worse than eBPF by more than 0.1 | 0.32 | 0.46 | −0.14 | 0.30 | 0.30 | −0.14 [−0.24, −0.03] | 0.64 | **fails** |

(`sda<k>`, `sd<k>`: maximum RTT of the active-only and all-sockets poller arms at interval k ms;
eBPF: `ebpf_srtt_max_us`.)

- **A1 holds.** As fixed in advance: with active-only polling every 100 ms and per-namespace hash
  tables, polling matched eBPF on these bursts even in 1 s windows. The interval sits well inside the
  margin and no single victim changes the result.
- **A2 holds, but rests on some victims.** The mixed-model interval includes 0, and leaving out
  productcatalogservice raises the p-value to 0.066. The gain came from Block P's four victims (below).
- **A3 fails.** Active-only polling once per second did not reach eBPF (MRR 0.32 against 0.46); the
  interval of the difference lies wholly below 0. Non-inferiority is not shown; at this resolution a
  poller needs a short interval as well as skipping idle sockets.

## Secondary tests (uncorrected)

| | Test | Window | MRR a | MRR b | Diff | p | Mixed model [95% CI] | LOVO max p | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A1 | `sda100` ≥ eBPF − 0.1 | 5 s | 0.66 | 0.73 | −0.07 | 8.7 × 10⁻⁶ | −0.07 [−0.12, −0.02] | 2.1 × 10⁻⁴ | holds (interval reaches past the margin) |
| A2 | `sda100` > `sd100` | 5 s | 0.66 | 0.66 | +0.01 | 0.70 | +0.01 [−0.05, 0.06] | 0.84 | fails |
| A3 | `sda1000` ≥ eBPF − 0.1 | 5 s | 0.51 | 0.73 | −0.22 | 0.90 | −0.22 [−0.32, −0.12] | 0.97 | fails |
| B1 | eBPF > `sd100` | 1 s | 0.46 | 0.45 | +0.01 | 0.075 | +0.01 [−0.13, 0.14] | 0.24 | fails |
| B2 | eBPF > `sd1000` | 1 s | 0.46 | 0.35 | +0.11 | 3.4 × 10⁻⁴ | +0.11 [−0.07, 0.28] | 0.0055 | holds (interval includes 0) |
| B3 | `A0+K+S+SDA100` ≥ E − 0.1 | 1 s | 0.47 | 0.47 | −0.00 | 0.015 | −0.00 [−0.11, 0.10] | 0.054 | holds (not robust to victim) |

- In 5 s windows, the advantage of active-only polling over all-sockets polling vanished (A2), as
  expected if idle sockets matter mostly when the scorer ranks on the seconds between bursts.
- **B1 did not replicate Block P's exploratory 1 s gap** over all eight victims: eBPF and the
  all-sockets 100 ms poller came out nearly equal (0.46 and 0.45). On Block P's four victims the gap did
  replicate (exploratory, below); on the four new ones it reversed.
- B2 repeats Block P's secondary P1: eBPF beat all-sockets polling once per second in 1 s windows.

## D1: accuracy (pooled, 80 runs)

Maximum RTT of each source, and the arms:

| Source | 1 s AC@1 | 1 s MRR | 5 s AC@1 | 5 s MRR |
| --- | --- | --- | --- | --- |
| eBPF | 0.26 | 0.46 | 0.62 | 0.73 |
| `ss`, 1 s | 0.17 | 0.37 | 0.41 | 0.55 |
| sock_diag, all sockets, 100 ms | 0.26 | 0.45 | 0.53 | 0.66 |
| sock_diag, all sockets, 200 ms | 0.20 | 0.42 | 0.50 | 0.65 |
| sock_diag, all sockets, 500 ms | 0.25 | 0.44 | 0.50 | 0.63 |
| sock_diag, all sockets, 1 s | 0.17 | 0.35 | 0.35 | 0.51 |
| sock_diag, active only, 100 ms | 0.33 | 0.48 | 0.54 | 0.66 |
| sock_diag, active only, 200 ms | 0.26 | 0.44 | 0.53 | 0.66 |
| sock_diag, active only, 500 ms | 0.28 | 0.44 | 0.51 | 0.64 |
| sock_diag, active only, 1 s | 0.11 | 0.32 | 0.34 | 0.51 |
| E (eBPF arm) | 0.28 | 0.47 | 0.65 | 0.76 |
| A0+K+S+SD100 (no eBPF) | 0.20 | 0.40 | 0.56 | 0.69 |
| A0+K+S+SDA100 (no eBPF) | 0.30 | 0.47 | 0.54 | 0.67 |

MRR in 1 s windows by victim group: on Block P's victims eBPF 0.51, `sd100` 0.42, `sda100` 0.55; on the
new victims eBPF 0.41, `sd100` 0.48, `sda100` 0.41. By burst level: at 0.25 s eBPF 0.41, `sd100` 0.35,
`sda100` 0.40; at 0.5 s eBPF 0.50, `sd100` 0.56, `sda100` 0.55 (`accuracy.csv`).

## D2: cost of the 100 ms poller

With the active-only arms computed in the same pass (160 node-runs):

| Node | Pods | % of one core | ms per pod per poll |
| --- | --- | --- | --- |
| 172.31.25.106 | 5 | 0.30 (sd 0.03) | 0.060 |
| 172.31.30.168 | 7 | 0.37 (sd 0.01) | 0.053 |

About 0.055% of a core per pod at 100 ms, as in Block P (0.063%): skipping idle sockets costs nothing
measurable, since the poller reads the same sockets and only filters them.

## D3: Block P's post-hoc approximation against the real active-only arm

| Window | Approximation (`sd100`, repeats set to 0) | Real `sda100` | Same rank |
| --- | --- | --- | --- |
| 1 s | 0.478 | 0.477 | 50% of runs |
| 5 s | 0.684 | 0.661 | 73% of runs |

At 1 s polling: approximation 0.41, real `sda1000` 0.32 (1 s windows). The approximation used in Block P
matched the real 100 ms arm on average, though run by run they ranked the victim alike only half the time
in 1 s windows.

## D4: MRR per victim (1 s windows)

| Victim | eBPF | `sd100` | `sda100` |
| --- | --- | --- | --- |
| adservice | 0.75 | 0.68 | 0.77 |
| cartservice | 0.45 | 0.31 | 0.43 |
| checkoutservice | 0.10 | 0.19 | 0.11 |
| currencyservice | 0.38 | 0.37 | 0.35 |
| paymentservice | 0.09 | 0.50 | 0.09 |
| productcatalogservice | 0.58 | 0.55 | 0.74 |
| recommendationservice | 0.63 | 0.44 | 0.67 |
| shippingservice | 0.68 | 0.56 | 0.66 |

eBPF and the active-only poller moved together victim by victim. Both did poorly on checkout and payment,
where the all-sockets poller did better.

## D5: RCAEval rankers (1 s windows, arms E, SD100, SDA100)

| Ranker | E AC@1 | SD100 AC@1 | SDA100 AC@1 | E MRR | SD100 MRR | SDA100 MRR |
| --- | --- | --- | --- | --- | --- | --- |
| BARO | 0.14 | 0.59 | 0.51 | 0.34 | 0.75 | 0.69 |
| N-Sigma | 0.30 | 0.61 | 0.64 | 0.53 | 0.78 | 0.80 |
| ε-Diagnosis | 0.00 | 0.04 | 0.01 | 0.16 | 0.18 | 0.17 |
| CIRCA | 0.09 | 0.16 | 0.07 | 0.24 | 0.33 | 0.27 |
| PC-PageRank | 0.12 | 0.16 | 0.11 | 0.31 | 0.33 | 0.31 |
| RCD | 0.30 | 0.15 | 0.44 | 0.49 | 0.35 | 0.61 |

All 1,440 calls (6 rankers × 3 arms × 80 runs) finished. The E arm holds seven metrics (run-queue latency,
RTT and retransmissions), the polling arms two (mean and maximum RTT), so the arms are not matched in size
and the rankers that take a maximum over metrics (BARO, N-Sigma) favour the smaller arms, as in RQ3.
Between the two polling arms there was no consistent direction: active-only polling was better under
N-Sigma and RCD, worse under BARO, CIRCA and PC-PageRank.

## Exploratory, not registered

Written after the registered analysis, from `analysis/activepoll_explore.py` (output in `explore.txt`).
All p-values uncorrected.

- **Where A2 comes from.** On Block P's four victims, active-only polling beat all-sockets polling
  (0.55 against 0.42, p = 0.001), and eBPF beat all-sockets polling (0.51 against 0.42, p = 0.004),
  replicating Block P's 1 s gap on fresh runs. On the four new victims neither held (`sda100` 0.41,
  eBPF 0.41, `sd100` 0.48). Leaving out productcatalogservice gives A2 its highest p (0.066);
  leaving out paymentservice gives its lowest (6 × 10⁻⁵).
- **Low-traffic victims.** In the baseline, eBPF saw no segment on checkout in 56% of seconds and on
  payment in 59%; the active-only arm found no active socket in 68% and 74%, and the all-sockets arm
  repeated its previous value in 76% of them. Elsewhere eBPF saw traffic in at least 90% of seconds. On
  these two victims eBPF and the active-only arm ranked the victim poorly (MRR 0.09–0.11), and the
  all-sockets poller did better (0.19 and 0.50), plausibly because a stale RTT raised by a burst stays in
  place until the next segment and so lasts over more seconds of the fault window. Here, reporting
  nothing for idle connections cost accuracy rather than gained it; this was not tested.
- **5 s windows, Block P's comparison on these runs.** eBPF beat all-sockets polling every 100 ms
  (0.73 against 0.66, p = 0.011, mixed model +0.08 [0.02, 0.13], leave-one-victim-out max p = 0.042), and
  the poller was still non-inferior by the registered Wilcoxon test (p = 1.3 × 10⁻⁵), though the mixed
  model's lower bound (−0.13) passes the margin. Block P (four victims) found 0.71 against 0.69. With
  eight victims the 5 s gap is larger than in Block P, but within the margin.

## Deviations from the plan

- **Smoke test.** Before the block, one run (`BLOCK=Q`, paymentservice, 100 ms × 0.25 s, in
  `results-smoke/active-q`) checked the label fields and the new poller columns. It is not part of the
  results and, like the smoke tests of the other blocks, is not committed.
- **Placement.** `place.sh` was run with `VICTIMS` set to the eight victims, so that they were spread four
  per node; its default lists only Block P's four. `PREREG.md` said "spread over both nodes by
  `place.sh`" without naming the variable.
- **Compression.** As for the other blocks, `metrics.csv` was gzipped after the fetch for the repository;
  the analysis reads either.
