# Sub-second socket polling against eBPF on delay bursts (Block P): results

Plan: `PREREG.md` in this folder (commit 5a4409a, pushed to the public repository before the cluster
was launched). Analysis: `analysis/fastpoll.py` from that commit; after the data came in, only its
LaTeX table was changed, to add the 1 s windows and the two arms. Outputs: `tests.csv` (P1–P3),
`accuracy.csv` (Q1), `poller_cost.csv` (Q2), `sd_vs_ss.csv` (Q3), the same with `_w1` for 1 s windows,
and `paper/tables/fastpoll.tex`.

Reproduce with:

```
python3 analysis/fastpoll.py . --tex paper/tables/fastpoll.tex
```

## Setup as run

As registered:

- **Cluster.** Two `c6i.xlarge` nodes (4 vCPU, 8 GiB, kernel 7.0.0-1021-aws) in ap-south-1, k3s
  v1.37.3, Online Boutique v0.10.7 with 30 users, deployments spread by `place.sh`.
- **Hash tables.** `prep_fast.sh` set `tcp_child_ehash_entries=1024` on both nodes at 19:28:30 UTC and
  recreated every pod; all pods started between 19:28:32 and 19:28:34 (`prep.txt`). The host table had
  65,536 entries. The runner checked the setting on both nodes before the first run and recorded it in
  every `label.json` (`child_ehash`: 1024).
- **Runs.** 100 ms delay bursts of 0.5 s and 0.25 s every 7 s for 90 s, on currencyservice,
  productcatalogservice, cartservice and recommendationservice, 4 repeats, seeded random order: 32 runs.
  Every run injected 13 bursts (`inject.log`). Started 19:33:17 UTC and finished 21:41:44 UTC on
  2026-12-08. 32 of 32 runs valid; no container restarted.
- **Poller.** The sock_diag poller ran every 100 ms on both nodes in every run, with 2,059 polls per
  node and run. On the victim, every tick of every run had the eBPF, `ss` and 100 ms arms; the 1 s arm
  (every tenth poll) was missing in 2–6 of 206 ticks per run, where no tenth poll fell in the tick.

## Registered hypotheses (5 s windows, Holm over P1–P3)

| | Hypothesis | MRR a | MRR b | Diff | p | Holm p | Mixed model [95% CI] | LOVO max p | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P1 | `ebpf_srtt_max_us` better than `sd1000_rtt_max_ms` | 0.71 | 0.69 | +0.02 | 0.39 | 0.39 | +0.02 [−0.19, 0.23] | 0.72 | **fails** |
| P2 | `sd100_rtt_max_ms` not worse than `ebpf_srtt_max_us` by more than 0.1 | 0.69 | 0.71 | −0.02 | 0.0016 | 0.0049 | −0.02 [−0.12, 0.09] | 0.022 | **holds** |
| P3 | `A0+K+S+SD100` not worse than `E` by more than 0.1 | 0.64 | 0.73 | −0.08 | 0.020 | 0.040 | −0.08 [−0.19, 0.03] | 0.12 | **holds** (not robust to victim) |

- **P1 fails.** As fixed in advance: the burst advantage over 1 s polling did not replicate on this
  cluster when the 1 s poller is sock_diag.
- **P2 and P3 hold.** Polling every 100 ms with per-namespace tables matched eBPF on these bursts. P3's
  mixed-model interval reaches below −0.1 and one victim left out raises its p to 0.12, so it rests
  partly on which victims are sampled. P2's lower bound is −0.116, just past the margin.
- **Read together**, the three tests do not show that sub-second polling was needed: eBPF did not beat
  sock_diag at 1 s (P1), and Q1 shows no trend with the interval. P1 failing does not show that 1 s polling
  is non-inferior, though; the exploratory tests below do not show that either.

## Q1: accuracy by polling interval (pooled, 32 runs)

Max RTT of each source, and the two arms of P3:

| Source | 5 s AC@1 | 5 s MRR | 1 s AC@1 | 1 s MRR |
| --- | --- | --- | --- | --- |
| eBPF | 0.44 | 0.71 | 0.31 | 0.53 |
| `ss`, 1 s | 0.34 | 0.56 | 0.12 | 0.34 |
| sock_diag, 100 ms | 0.47 | 0.69 | 0.06 | 0.36 |
| sock_diag, 200 ms | 0.53 | 0.72 | 0.06 | 0.35 |
| sock_diag, 500 ms | 0.53 | 0.69 | 0.03 | 0.31 |
| sock_diag, 1000 ms | 0.50 | 0.69 | 0.06 | 0.28 |
| E (eBPF arm) | 0.50 | 0.73 | 0.41 | 0.56 |
| A0+K+S+SD100 (no eBPF) | 0.44 | 0.64 | 0.16 | 0.37 |

By burst level (5 s windows, MRR): at 0.25 s, eBPF 0.70, sock_diag 0.55–0.63, `ss` 0.46; at 0.5 s,
eBPF 0.72, sock_diag 0.78–0.83, `ss` 0.66 (`accuracy.csv`).

## Secondary: 1 s windows

| | MRR a | MRR b | Diff | Holm p | Mixed model [95% CI] | LOVO max p | Result |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P1 | 0.53 | 0.28 | +0.25 | 0.0001 | +0.25 [0.07, 0.43] | 0.0009 | holds |
| P2 | 0.36 | 0.53 | −0.17 | 1.0 | −0.17 [−0.33, 0.00] | 0.94 | fails |
| P3 | 0.37 | 0.56 | −0.19 | 1.0 | −0.19 [−0.34, −0.05] | 0.89 | fails |

With 1 s windows, eBPF localised the bursts better than polling at every interval, and polling every
100 ms was barely better than polling every 1 s (MRR 0.36 against 0.28). The gap at this resolution is
therefore not explained by the polling interval.

## Q2: cost of the 100 ms poller

With per-namespace tables and live application traffic (64 node-runs, 5 and 7 pods):

| Node | Pods | % of one core | ms per pod per poll |
| --- | --- | --- | --- |
| 172.31.3.41 | 5 | 0.32 (sd 0.01) | 0.065 |
| 172.31.4.247 | 7 | 0.44 (sd 0.01) | 0.062 |

That is about 0.063% of a core per pod at 100 ms. Assuming linear growth, as registered, 212 pods would
need about 13% of a core at 100 ms and 1.3% at 1 s; the CO-RE eBPF collector used 1.9% at 212 pods in the
traffic test (`results-aws-traffic/`). The per-pod cost is close to the 0.047 ms measured there with
idle extra pods.

## Q3: sock_diag at 1 s against `ss` at 1 s

Both read `tcpi_rtt` of the established sockets in the pod's namespace once per second. They did not rank
the victim alike: the same rank in 34% of runs, mean difference in reciprocal rank +0.13 for sock_diag
with 5 s windows (exploratory two-sided Wilcoxon p = 0.023) and −0.07 with 1 s windows (p = 0.084, 41%
same rank).

## Exploratory, not registered

- **The earlier contrast, in the same runs.** eBPF's max RTT against `ss` at 1 s, the metric-level test
  of Block R (R5), came out as there: MRR 0.71 against 0.56 (one-sided p = 0.036; Block R: 0.76 against
  0.56). The arm-level contrast of E against the `ss` 1 s arm was smaller (0.73 against 0.63, p = 0.13).
  So with 5 s windows, the burst advantage of eBPF over 1 s polling held against `ss` but not against
  sock_diag reading the same field at the same rate.
- **The phase of the `ss` sample alone does not explain Q3.** The burst period (7 s) is a whole number of
  ticks, so each poller samples every burst at about the same phase within a run. The phase of the `ss`
  sample relative to burst onset did not predict its rank (Spearman ρ = −0.07, p = 0.70, 5 s windows).

The rest of this section was written after the analysis above, from `analysis/fastpoll_explore.py`
(output in `explore.txt`).

- **Each interval, tested.** In 5 s windows, sock_diag was non-inferior to eBPF (margin 0.1) at 100 ms
  (p = 0.0016) and 200 ms (p = 0.0012), not clearly at 500 ms (p = 0.049, leave-one-victim-out max
  p = 0.21) or 1 s (p = 0.066). In 1 s windows, eBPF beat sock_diag at every interval (p ≤ 3.4 × 10⁻⁴,
  leave-one-victim-out max p ≤ 0.0066). All uncorrected.
- **Q3: the two 1 s pollers sample at different instants.** `ss` runs when the tick ends and is stamped
  with that time; the sock_diag 1 s arm is one poll at a fixed point inside the tick. The `ss` series
  correlates best with sock_diag one row later (median correlation 0.68 against 0.56 in the same row),
  and the victim's `ss` score peaks one second earlier in the burst cycle than sock_diag's. A burst lifts
  the smoothed RTT only briefly, so each poller catches a different subset of bursts: of 416, sock_diag
  at 1 s caught 66% and `ss` 61% (value around the burst above the 95th percentile of the baseline), and
  they disagreed on 16%. Per run, the difference in bursts caught tracked the difference in reciprocal rank
  only weakly (Spearman 0.32, p = 0.073). This explains part of Q3 at most.
- **1 s windows: the gap is between the bursts, not in them.** 100 ms polling caught 80% of bursts and
  eBPF 83%; they disagreed on 5%, and the victim's mean score in the second after onset was similar
  (48 and 51). Only 14% of 1 s windows hold a burst, so scorer v3 (median over the fault window) ranks on
  the seconds between bursts. There, the victim's median score was similar for both (0.67 and 0.64), but
  the strongest other service scored 0.99 under sock_diag against 0.69 under eBPF. For sock_diag that
  service was email in 10 runs and payment in 4; for eBPF never one of the four low-traffic services.
- **Stale RTTs of idle connections.** On payment, checkout, email and shipping, 61% of sock_diag's 1 s
  values repeated the previous second's exactly (15% elsewhere): the poller reports the last smoothed RTT
  of an established socket even when no segment has passed. eBPF saw no segment in 60%, 53%, 41% and
  12% of their seconds and recorded 0. Removing these four services as candidates, post hoc (no victim is
  one of them), raised sock_diag's 1 s MRR from 0.36 to 0.45 and `ss`'s from 0.34 to 0.44, while eBPF's
  stayed 0.53. Stale values thus account for about half of the gap. A poller that skips sockets with no
  data since its last poll (`tcpi_last_data_recv`) might close more of it; not tested.

## Deviations from the plan

- **Smoke test.** Before the block, one run (`BLOCK=P SERVICES=currencyservice REPEATS=1`, 100 ms × 0.5 s,
  in `/pilot/smoke-fast`) checked the label fields and the poller output. It is not part of the results
  and, like the smoke tests of the other blocks, is not committed.
- **Check on the first runs.** After the first six runs, the analysis was run once on a copy of them to
  check that it runs on Block P data, and the victim's metrics were checked for completeness. Nothing was
  changed afterwards except the LaTeX table described above.
- The analysis had also been run once before the block on relabelled Block R data, as stated in
  `PREREG.md`.
