# Sub-second socket polling against eBPF on delay bursts (Block P): pre-registration

Written 2026-12-09, before the cluster was launched and before any run. The runner
(`scripts/aws/run_cluster.sh`, `BLOCK=P`; `scripts/aws/prep_fast.sh`), the collector change
(`collector/collector2.py --fast-poll`) and the analysis (`analysis/fastpoll.py`) are committed with
this file, and the commit is pushed to the public repository before the first run. The analysis was
checked once on copies of the Block R burst runs, with the 1 s `ss` columns relabelled as fast-poll
columns, to make sure it runs; no Block P data existed then.

## Why

eBPF localised sub-second delay bursts better than 1 s socket polling, on the virtual machine and in
Block R. The paper concluded that eBPF's value lies in temporal resolution. Polling faster than 1 s was
not tested, because the scaling test showed it to be expensive. The traffic and hash-table test
(`results-aws-traffic/`) then showed that most of that expense came from the TCP hash table shared by
all network namespaces: with one table per namespace, a sock_diag poll cost about 0.047 ms per pod.
Sub-second polling is therefore affordable, and whether it closes the gap to eBPF on bursts is open.

## Design

- **Cluster.** As in Block R: two `c6i.xlarge` nodes (4 vCPU, 8 GiB, Ubuntu 24.04, kernel 7.0) in
  ap-south-1, k3s v1.37.3, Online Boutique v0.10.7 with 30 users, deployments spread over both nodes
  by `place.sh`.
- **Hash tables.** `prep_fast.sh` sets `net.ipv4.tcp_child_ehash_entries=1024` on both nodes and then
  recreates every pod, so the application runs with one table per namespace. It checks that every pod
  started after the setting, and the runner refuses to start if a node has the setting at 0.
- **Faults.** The two burst levels of Block R: 100 ms of delay for 0.5 s or 0.25 s, every 7 s, for 90 s,
  on the victim's interface. Victims: currencyservice, productcatalogservice, cartservice,
  recommendationservice. 4 repeats: 2 levels × 4 victims × 4 repeats = 32 runs, in a seeded random
  order. Baseline 90 s, tail 15 s, cooldown 30 s, as in Block R.
- **Collection.** `collector2.py` on every node as in Block R (1 s ticks, CO-RE eBPF, counters, `ss` at
  1 s), plus the sock_diag poller every 100 ms over the node's pods. From its polls, each tick gets the
  arms at 100, 200, 500 and 1000 ms (every 1st, 2nd, 5th and 10th poll), each with the mean and the
  maximum smoothed RTT. All arms come from the same runs. The poller's CPU time is recorded per node and
  run.
- **Analysis.** As in Block R: 5 s windows aligned to the injection, scorer v3, max over a source's
  metrics, reciprocal rank of the victim per run.

## Hypotheses and tests (fixed now)

Both burst levels pooled (32 runs). One-sided Wilcoxon signed-rank tests on the per-run difference in
reciprocal rank (zero differences split), Holm-corrected over P1–P3, α = 0.05; non-inferiority margin
0.1, as in the replication. The mixed model with a random intercept per victim and leave-one-victim-out
are reported as robustness, as before.

| | Hypothesis | Test |
| --- | --- | --- |
| P1 | eBPF's maximum RTT localises bursts better than sock_diag polled at 1 s (R5 with the production poller) | `ebpf_srtt_max_us` > `sd1000_rtt_max_ms` |
| P2 | sock_diag polled every 100 ms is not worse than eBPF by more than 0.1 | `sd100_rtt_max_ms` ≥ `ebpf_srtt_max_us` − 0.1 |
| P3 | The best telemetry without eBPF, with 100 ms polling, is not worse than the eBPF arm by more than 0.1 | `A0+K+S+SD100` ≥ `E eBPF` − 0.1 |

## Reported without a directional hypothesis

- **Q1.** AC@1 and MRR of the maximum RTT at every polling interval, of eBPF and of `ss` at 1 s, and of
  each two-metric arm, per burst level and pooled.
- **Q2.** The 100 ms poller's CPU time per node in % of one core, and in ms per pod per poll, with
  per-namespace tables and live application traffic.
- **Q3.** `sd1000` against `ss1`: both poll every second, so they should rank the victim alike; the mean
  paired difference in reciprocal rank shows whether they do.
- Everything again with 1 s windows (secondary).

## Interpretation, fixed in advance

- **P1 holds.** The replication's burst result does not depend on `ss`; it holds against the
  production poller.
- **P2 and P3 hold.** With per-namespace hash tables, polling every 100 ms matches eBPF on these bursts
  at low cost. The paper then says that eBPF's resolution advantage over polling depends on the polling
  interval an operator can afford, and that per-namespace tables make sub-second intervals affordable;
  eBPF's distinct value narrows to what polling cannot see at any interval (per-event attribution,
  off-CPU waits, culprits). Q1 shows from which interval polling catches up.
- **P2 or P3 fails.** Non-inferiority of 100 ms polling is not shown. The paper reports the observed
  difference and its interval and keeps the claim that eBPF's resolution helped on bursts, now against
  sub-second polling as well, if the difference favours eBPF.
- **P1 fails.** The burst advantage over 1 s polling did not replicate on this cluster; the paper says so.

## Known limits, stated in advance

- One fault type (delay bursts injected by NetEm) at two levels, one application, one node type.
- The smoothed RTT that sock_diag reads is an average over segments, so a poller sees a burst only while
  it lasts in that average; eBPF reads every segment. This is the property being tested, not a flaw, but
  it means the result applies to RTT-based detection.
- The poller's cost is measured on two nodes with about seven pods each. Its cost at other pod counts
  follows from the per-pod cost under the assumption, supported by the hash-table test, that it grows
  linearly.
- With 32 runs over 4 victims, only large differences are detectable; a failed non-inferiority test is
  not evidence of a difference.
