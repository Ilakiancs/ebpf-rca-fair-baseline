# Active-only socket polling against eBPF on delay bursts (Block Q): pre-registration

Written 2026-12-09, before the cluster was launched and before any run. The poller change
(`collector/core/sockdiag.c`), the collector change (`collector/collector2.py`, the `sda` arms), the
runner (`scripts/aws/run_cluster.sh`, `BLOCK=Q`; `scripts/aws/prep_fast.sh`) and the analysis
(`analysis/activepoll.py`) are committed with this file, and the commit is pushed to the public
repository before the first run. The poller change was tested on a local Linux VM with one busy and one
idle connection. The analysis was checked once on copies of the Block P runs, with stand-in active-only
columns made by the post-hoc approximation described below, to make sure it runs; no Block Q data
existed then.

## Why

In Block P (`results-aws-fast/`), eBPF's maximum RTT localised sub-second delay bursts better than a
sock_diag poller at every interval from 100 ms to 1 s when the analysis used 1 s windows (MRR 0.53
against 0.28–0.36). An exploratory analysis after the registered one (`analysis/fastpoll_explore.py`)
found that the poller caught about as many bursts as eBPF (80% against 83%), and that about half of the
gap came from the seconds between bursts: the poller keeps reporting the last smoothed RTT of idle
connections, while eBPF, which runs on every received segment, reports nothing for them. Treating a
1 s value equal to the previous one as "no traffic" (0, as eBPF reports it) raised the 100 ms poller's
MRR from 0.36 to 0.51, against 0.53 for eBPF. That approximation was chosen after seeing the data. This
block tests the idea with a poller built for it, on fresh runs and more victims.

## Design

- **Cluster.** As in Block P: two `c6i.xlarge` nodes (4 vCPU, 8 GiB, Ubuntu 24.04) in ap-south-1,
  k3s v1.37.3, Online Boutique v0.10.7 with 30 users, deployments spread over both nodes by `place.sh`.
- **Hash tables.** `prep_fast.sh` (with `OUT=/pilot/results-aws-active`) sets
  `net.ipv4.tcp_child_ehash_entries=1024` on both nodes and recreates every pod; the runner refuses to
  start if a node has the setting at 0.
- **Faults.** The two burst levels of Blocks R and P: 100 ms of delay for 0.5 s or 0.25 s, every 7 s, for
  90 s, on the victim's interface. Victims: Block P's four (currencyservice, productcatalogservice,
  cartservice, recommendationservice) and four not used before (adservice, checkoutservice,
  shippingservice, paymentservice), which include services with little traffic. 5 repeats:
  2 levels × 8 victims × 5 repeats = 80 runs, in a seeded random order. Baseline 90 s, tail 15 s,
  cooldown 30 s.
- **Collection.** As in Block P: `collector2.py` on every node (1 s ticks, CO-RE eBPF, counters, `ss` at
  1 s) and the sock_diag poller every 100 ms. Each tick keeps Block P's all-sockets arms `sd<k>` at
  100, 200, 500 and 1000 ms (every 1st, 2nd, 5th and 10th poll) and adds, from the same polls, the
  active-only arms `sda<k>`: only sockets that received a segment in the last k ms,
  `min(tcpi_last_data_recv, tcpi_last_ack_recv) < k`, i.e. since that arm's previous poll. A pod whose
  polls in a tick found sockets but none active gets 0, the value eBPF reports when it sees no segment.
  Every arm reads `tcpi_rtt`, the smoothed RTT that `ss` reports. The poller's CPU time is recorded per
  node and run.
- **Analysis.** As in Block P: windows aligned to the injection, scorer v3, max over a source's metrics,
  reciprocal rank of the victim per run. **1 s windows are primary here**, because that is where Block P
  found the gap; 5 s windows are secondary.

## Hypotheses and tests (fixed now)

Both burst levels and all eight victims pooled (80 runs). One-sided Wilcoxon signed-rank tests on the
per-run difference in reciprocal rank (zero differences split), Holm-corrected over A1–A3, α = 0.05;
non-inferiority margin 0.1, as before. The mixed model with a random intercept per victim and
leave-one-victim-out are reported as robustness.

| | Hypothesis (1 s windows) | Test |
| --- | --- | --- |
| A1 | Active-only polling every 100 ms is not worse than eBPF by more than 0.1 | `sda100_rtt_max_ms` ≥ `ebpf_srtt_max_us` − 0.1 |
| A2 | Active-only polling every 100 ms beats all-sockets polling at the same interval | `sda100_rtt_max_ms` > `sd100_rtt_max_ms` |
| A3 | Active-only polling every 1 s is not worse than eBPF by more than 0.1 | `sda1000_rtt_max_ms` ≥ `ebpf_srtt_max_us` − 0.1 |

## Secondary tests (reported uncorrected, with the same robustness checks)

- A1–A3 in 5 s windows.
- **B1.** eBPF beats all-sockets polling every 100 ms in 1 s windows (Block P's exploratory result, on
  fresh data).
- **B2.** eBPF beats all-sockets polling every 1 s in 1 s windows (Block P's secondary P1).
- **B3.** The best telemetry without eBPF with active-only 100 ms polling (`A0+K+S+SDA100`) is not
  worse than the eBPF arm by more than 0.1, in 1 s windows.

## Reported without a directional hypothesis

- **D1.** AC@1 and MRR of the maximum RTT of eBPF, `ss` at 1 s, and both poller arms at every interval,
  and of the two-metric arms, per burst level, per victim group (Block P's victims, the new ones) and
  pooled, in both window sizes.
- **D2.** The poller's CPU time per node, as in Block P.
- **D3.** Block P's post-hoc approximation (a 1 s value equal to the previous one set to 0) computed on
  these runs, against the real active-only arm: MRR of each, and the share of runs in which they rank the
  victim the same.
- **D4.** MRR per victim of eBPF, `sd100` and `sda100`.
- **D5.** RCAEval's six rankers (`analysis/baselines.py --aws --window 1`, as for the other AWS blocks)
  on the arms E, SD100 and SDA100, in 1 s windows: AC@1 per ranker.

## Interpretation, fixed in advance

- **A2 holds.** Idle connections cost the all-sockets poller accuracy, confirming the mechanism found in
  Block P with a poller built to avoid it.
- **A1 holds** (with or without A3). With active-only polling every 100 ms and per-namespace hash tables,
  polling matches eBPF on these bursts even in 1 s windows. The paper then says that eBPF's remaining
  advantage on bursts in Block P came from which sockets it observes, not from per-event resolution, that
  a poller can copy this, and that eBPF's distinct value narrows to what polling cannot see (per-event
  attribution, off-CPU waits, culprits). A3 then says whether 1 s polling suffices.
- **A1 fails.** Non-inferiority of active-only 100 ms polling is not shown. If eBPF's MRR is higher, the
  paper keeps the claim that eBPF localised bursts better at fine resolution, now against the strongest
  poller we built, and reports the difference and its interval. A failed non-inferiority test is not
  evidence of a difference.
- **A2 fails.** Removing idle connections did not help the poller; the paper withdraws the exploratory
  explanation from Block P.

## Known limits, stated in advance

- One fault type (delay bursts injected by NetEm) at two levels, one application, one node type.
- "Active" means a received segment within the window. A socket that only sends, with ACKs delayed past
  the window, would be left out; in a request-response application this should be rare.
- The poller reads the smoothed RTT; eBPF reads it on every received segment. The active-only arm removes
  idle sockets but still samples each socket only at poll times.
- The poller's cost is measured on two nodes with about seven pods each, as in Block P.
- New victims with little traffic may be hard for every source to localise; D1 and D4 report them
  separately.
