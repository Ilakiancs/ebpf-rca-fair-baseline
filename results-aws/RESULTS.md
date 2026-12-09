# Multi-node replication and new faults: results

Plan: `PREREG.md` in this folder (commit e9de6c1, before the first Block R run; Amendment 1 in
d0eebcb, before any Block X run). Analysis: `analysis/aws.py`, unchanged since that commit.
Outputs: `aws_tests.csv` and `aws_arms.csv` (5 s windows, primary), `aws_tests_w1.csv` and
`aws_arms_w1.csv` (raw 1 s rows).

Reproduce with `PYTHONHASHSEED=0 python3 analysis/aws.py .` and `... --window 1`.

## Setup as run

- **Cluster.** Two `c6i.xlarge` nodes (4 vCPU, 8 GiB, x86-64, Ubuntu 24.04, kernel 7.0) in
  ap-south-1, running k3s v1.37.3. Online Boutique v0.10.7 has its deployments spread over both nodes,
  with the victims placed round-robin.
- **Collection.** `collector2.py` runs on every node at 1 s, and the rows of both nodes are merged.
  Faults are injected on the victim's node.

## Runs

| Block | Folder | Runs | Valid | Notes |
| --- | --- | --- | --- | --- |
| R, replication | `results-aws/` | 72 | 72 | |
| N, non-stationary load | `results-aws-ns/` | 49 | 48 | 1 run with a real restart, rerun after Block X (valid) |
| F, new faults | `results-aws-new/` | 48 | 48 | |
| X, Sock Shop | `results-aws-x/` | 48 | 48 | after the deployment fix; see Deviations |

## Primary family: Block R (Holm over R1–R5, α = 0.05, 5 s windows)

RR is the mean reciprocal rank of the victim.

| | Contrast | n | RR a | RR b | Diff. | p (Holm) | Mixed model diff. [95% CI] | Leave-one-victim-out max p | Outcome |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R1 | neighbour: K not worse than E | 24 | 1.00 | 0.96 | +0.04 | 5.5e-6 | +0.04 [−0.04, 0.12] | 2.4e-5 | **holds** |
| R2 | loss: K not worse than E | 12 | 0.81 | 0.48 | +0.33 | 0.0010 | +0.33 [0.09, 0.58] | 0.0020 | **holds** |
| R3 | delay: S not worse than E | 12 | 0.61 | 0.67 | −0.06 | 0.25 | −0.06 [−0.22, 0.09] | 0.45 | **fails** |
| R4 | bursts: E better than A0+K+S+S1 | 24 | 0.81 | 0.53 | +0.28 | 0.0027 | +0.28 [0.08, 0.47] | 0.012 | **holds** |
| R5 | bursts: `ebpf_srtt_max_us` better than `ss1_rtt_max_ms` | 24 | 0.76 | 0.56 | +0.20 | 0.034 | +0.20 [−0.02, 0.42] | 0.16 | **holds** (not robust to victim) |

Reading, as fixed in the plan ("Interpretation, fixed in advance"):

- **R1, R2, R4 and R5 hold.** The steady-fault results for CPU contention and loss, and the eBPF
  advantage on sub-second bursts, replicate on multi-node x86.
- **R3 fails.**
  - On this hardware, 5 s socket polling did not reach eBPF for steady delay. The paper reports this as
    a limit of its claim.
  - At 1 s windows, R3 holds (p_Holm 0.039), but 5 s is the pre-registered setting.
- **R5's result depends on the victim mix.** Its mixed-model interval includes 0 and
  leave-one-victim-out reaches p = 0.16. It holds as tested, but it depends on which victims are in
  the set.
- **Later limited.** A pre-registered block on the same kind of cluster (`results-aws-fast/`) repeated
  the burst runs with a sock_diag poller. In 5 s windows, eBPF again beat `ss` at 1 s (0.71 against 0.56),
  but not sock_diag at 1 s (0.69), and polling every 100 ms was non-inferior. In 1 s windows, eBPF beat
  polling at every interval. A further pre-registered block (`results-aws-active/`, eight victims) found
  that a poller reading only sockets with new data every 100 ms matched eBPF in 1 s windows (0.48 against
  0.46), while once per second it did not (0.32).
  A last pre-registered cost block (`results-aws-costfast/`) found that this 100 ms poller cost less than
  the CO-RE eBPF collector on a node with 14 pods and heavy traffic, and up to 6.9 times more with hundreds
  of pods; the two broke even at about 16 to 114 pods, depending on traffic.

## Secondary (uncorrected)

### Block N: the same contrasts under non-stationary load

The load generator ran 1 to 3 replicas (30 users each), changed at random every 60–180 s
(`load.log` in each run).

| | Contrast | n | RR a | RR b | Diff. | p | Mixed model [95% CI] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| N1 | neighbour: K vs E | 16 | 1.00 | 0.97 | +0.03 | 4.8e-5 | +0.03 [−0.03, 0.09] |
| N2 | loss: K vs E | 8 | 0.82 | 0.61 | +0.20 | 0.0039 | +0.20 [−0.05, 0.45] |
| N3 | delay: S vs E | 8 | 0.54 | 0.81 | −0.27 | 0.79 | −0.27 [−0.51, −0.03] |
| N4 | bursts: E vs no-eBPF fast | 16 | 0.84 | 0.43 | +0.41 | 0.0019 | +0.41 [0.22, 0.61] |
| N5 | bursts: eBPF srtt max vs ss1 max | 16 | 0.86 | 0.56 | +0.30 | 0.0043 | +0.30 [0.11, 0.50] |

- N agrees with R. Counters are enough for CPU contention and loss, and eBPF wins on bursts.
- On delay, socket polling is clearly behind eBPF under changing load: its mixed-model interval lies
  entirely below 0.
- At 1 s windows, N4 (p = 0.10) and N5 (p = 0.43) are no longer significant. Under changing load, the
  burst advantage shows only at 5 s.

### Block F: new fault classes

| | Contrast | n | RR a | RR b | p |
| --- | --- | --- | --- | --- | --- |
| F1 | memory pressure (memory.high 16 MiB above use): K+ vs E+ | 16 | 1.00 | 1.00 | 3.2e-5 |
| F2 | I/O throttling (5 MB/s write limit): K+ vs E+ | 16 | 1.00 | 1.00 | 3.2e-5 |
| F3 | CPU culprit pod pinned to the victim's CPU: K vs E | 16 | 1.00 | 1.00 | 3.2e-5 |

- All three hold. Every run is ranked correctly by both arms, so eBPF adds nothing for these classes.
- Plain eBPF without the extended metrics is weaker for I/O (RR 0.66). The extended eBPF arm needs the
  new off-CPU metrics to match the extended counters.
- **Culprit attribution (descriptive).** The culprit pod's CPU use is visible in its own A0 metrics in
  16/16 culprit runs (mean 0.99 cores). The culprit has no baseline, so it is not ranked (plan,
  "Analysis").

### Block X: Sock Shop

| | Contrast | n | RR a | RR b | Diff. | p | Mixed model [95% CI] | Outcome |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| X1 | neighbour 3×100: K vs E | 12 | 1.00 | 1.00 | 0.00 | 2.4e-4 | 0.00 [0.00, 0.00] | holds |
| X2 | loss 5%: K vs E | 12 | 0.94 | 0.30 | +0.65 | 2.4e-4 | +0.65 [0.48, 0.82] | holds |
| X3 | delay 50 ms: S vs E | 12 | 0.54 | 0.60 | −0.06 | 0.12 | −0.06 [−0.24, 0.13] | **fails** |
| X4 | bursts 100×0.5: E vs no-eBPF fast | 12 | 0.61 | 0.58 | +0.03 | 0.50 | +0.03 [−0.03, 0.10] | **fails** |
| X5 | bursts: eBPF srtt max vs ss1 max | 12 | 0.61 | 0.51 | +0.10 | 0.13 | +0.10 [−0.01, 0.20] | **fails** |

- **Steady faults.** CPU contention and loss carry over to Sock Shop. For loss the counters are far ahead
  of eBPF (0.94 against 0.30).
- **Delay.** It fails again, as in R and N.
- **Bursts.** The eBPF advantage does **not** carry over. Under the plan's reading, this marks a claim
  that does not carry over to a second application.
- **Why bursts fail on Sock Shop.** No source localises delay well here (loss is fine: counters reach
  0.94). The best arm's AC@1 for bursts is 0.25, and for steady delay 0.33 (A0). Delay on a victim also raises the RTT seen by its callers
  (front-end, orders) and by its own database (for example catalogue-db). Ranked by `ebpf_srtt_max_us`,
  the top service in the 12 burst runs was front-end, carts, orders or catalogue-db, 3 runs each.
  Too few RTT samples is not the reason (`analysis/aws_burst_samples.py`, `burst_samples.csv`, added
  after review): in every burst run of R, N and X the victim had an eBPF srtt value in every 1 s row that
  overlapped a burst, and Sock Shop's victims carried more traffic than Online Boutique's despite only
  10 users (median 246 against 15–29 kB/s before injection).
- **At 1 s windows.** The results are the same: X1 and X2 hold, X3–X5 fail.
- **Rankers.** For steady faults, no RCAEval method found eBPF better: BARO and N-Sigma favoured K for
  neighbour, CIRCA favoured K for loss. For delay and bursts, only ε-Diagnosis favoured E (p = 0.031
  and 0.023).

## Exploratory

Per-arm RR at 5 s windows (`aws_arms.csv`):

| Block | Fault | A0 | K | S | E | A0+K+S+S1 | K+ | E+ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R | bdelay 100×0.25 | 0.25 | 0.26 | 0.29 | 0.75 | 0.39 | 0.26 | 0.70 |
| R | bdelay 100×0.5 | 0.43 | 0.35 | 0.28 | 0.86 | 0.67 | 0.35 | 0.86 |
| R | delay 50 | 0.46 | 0.64 | 0.61 | 0.67 | 0.83 | 0.64 | 0.67 |
| R | loss 5 | 0.25 | 0.81 | 0.49 | 0.48 | 0.58 | 0.81 | 0.47 |
| R | neighbor 1×50 | 0.75 | 1.00 | 0.51 | 1.00 | 1.00 | 1.00 | 1.00 |
| R | neighbor 3×100 | 0.40 | 1.00 | 0.51 | 0.92 | 1.00 | 1.00 | 0.92 |
| N | bdelay 100×0.25 | 0.25 | 0.40 | 0.31 | 0.81 | 0.45 | 0.40 | 0.75 |
| N | bdelay 100×0.5 | 0.25 | 0.18 | 0.26 | 0.88 | 0.41 | 0.18 | 0.88 |
| N | delay 50 | 0.40 | 0.41 | 0.54 | 0.81 | 0.59 | 0.41 | 0.81 |
| N | loss 5 | 0.33 | 0.82 | 0.45 | 0.61 | 0.81 | 0.82 | 0.61 |
| N | neighbor 1×50 | 0.44 | 1.00 | 0.29 | 1.00 | 1.00 | 1.00 | 1.00 |
| N | neighbor 3×100 | 0.34 | 1.00 | 0.61 | 0.93 | 1.00 | 1.00 | 0.93 |
| F | culprit 2 | 0.48 | 1.00 | 0.55 | 1.00 | 1.00 | 1.00 | 1.00 |
| F | io 5 | 1.00 | 1.00 | 0.18 | 0.66 | 0.97 | 1.00 | 1.00 |
| F | mem 16 | 0.97 | 1.00 | 0.27 | 0.97 | 1.00 | 1.00 | 1.00 |

- In Block R, the combined arm without eBPF (A0+K+S+S1) reached 0.83 on steady delay, above eBPF's 0.67.
  - Under changing load (N) it fell to 0.59, against eBPF's 0.81.
  - At the metric level, however, the polled mean stayed ahead under changing load too
    (`analysis/aws_delay_metrics.py`, `delay_metrics.csv`, added after review): MRR 1.00 for
    `ss1_rtt_mean_ms` and 0.94 for `ss_rtt_mean_ms`, against 0.88 for `ebpf_srtt_mean_us`. The arms fall
    behind because their maximum metrics (0.44–0.55 alone) dilute the mean.
- In Block R, `ss1_rtt_mean_ms` alone ranked the delay victim first in all 12 runs, and
  `ss_rtt_mean_ms` alone came out above `ebpf_srtt_mean`. The polled RTT metric carries the
  steady-delay signal. R3's shortfall comes from the S arm as a whole, where the other socket metrics
  dilute it. This is exploratory and was not tested.

### RCAEval rankers (1 s rows)

Produced by `analysis/baselines.py <block> --aws` (BARO, N-Sigma, ε-Diagnosis, CIRCA, PC-PageRank;
RCAEval 1.12.3), then `analysis/aws_generality.py`, which writes `aws_generality.csv`. All p-values
are two-sided Wilcoxon, uncorrected.

Added 2026-12-08, after review: RCD, which needs causal-learn 0.1.2.3 with the four patched files
RCAEval ships in `lib/causallearn/` (taken from RCAEval commit 3c3e25f), run separately with
`baselines.py <block> --aws --methods rcd` on the same six arms. All 1,728 RCD calls succeeded. The
same audit found that the Block N run redone after the excluded restart
(`20261207-103509_neighbor_cartservice_3x100_r1`) had never been given to the other five methods; they
were run on it then, so N1 now has n = 16 under every method. No conclusion changed: N1 under BARO
went from p = 0.0044 to 0.0084, still favouring K.

- **Overall accuracy.** Most methods are weak at 1 s. BARO's AC@1 is 0.12–0.38 in every condition of
  Blocks R and N, whatever the arm.
  - The causal methods did not gain from the 1 s rows (about five times as many samples as the VM's 5 s
    windows). On bursts, CIRCA and PC-PageRank placed the victim first in at most 0.33 of runs for any
    arm in R, N and X, against at most 0.31 on the VM. Across all conditions their mean AC@1 was 0.40
    (CIRCA) and 0.13 (PC-PageRank). Computed from the `baselines.csv` files after review.
  - RCD did gain. Its mean AC@1 over all conditions and arms was 0.51, and it placed the victim
    first in every noisy-neighbour run of R and N with both K and E (in X: 1.00 with K, 0.83 with E). On bursts its best arm reached 0.50.
- **Steady CPU, loss and culprit (R1, R2, N1, N2, F3).** No method found eBPF significantly better.
- **Delay (R3, N3).** Mixed. BARO favoured S in R and N (p = 0.035 and 0.031), and ε-Diagnosis favoured
  E in both (p = 0.018 and 0.031; N has 8 runs). Block N was left out of this line until the audit of
  2026-12-08.
- **Bursts (R4, N4).** N-Sigma, ε-Diagnosis and RCD favoured E over A0+K+S+S1 in both blocks
  (p ≤ 0.019; RCD: AC@1 0.42 against 0.00 in R, p = 0.0001; 0.19 against 0.00 in N, p = 0.019). On
  Sock Shop (X4) RCD showed no difference.
  BARO favoured the arm without eBPF in R (p = 0.0004).
- **Memory and I/O (F1, F2).** E+ was clearly better than K+ under BARO, N-Sigma and, for I/O, CIRCA:
  AC@1 0.88–1.00 against 0.19–0.44, p ≤ 0.005.
  - In the K+ arm these methods rank near-constant PSI `cpu.full` columns of other services first. For
    example, N-Sigma's top column was a PSI CPU column in all 32 memory and I/O runs (`cpu.full` in 27).
    In 22 of them it belonged to another service.
  - Without a noise floor, small deviations of such columns get large scores. This is the dilution
    effect of the main study.
  - RCD agreed with our ranker: AC@1 1.00 for both arms on memory, 0.94 (K+) and 1.00 (E+) on I/O.
  - The F1/F2 equivalence therefore holds under our ranker (scorer v3) and RCD, but not under the
    methods that score raw deviations.

## Deviations from the plan

1. **Block N validity check (35 runs falsely flagged).**
   - The runner's restart check counted the load generator, whose replicas Block N changes on purpose.
     Scaling it made 35 runs look as if a container had restarted.
   - The check was fixed to leave the load generator out (commit 00bac48).
   - Comparing `pods.json` between consecutive runs found no real restart or move in 34 of the 35 runs.
     Those were relabelled valid, and each label keeps `original_valid`, `original_invalid_reason`
     and `revalidated`.
   - One run had a real restart. It is excluded and was rerun after Block X, as the plan's rule for
     invalid runs says. The rerun is valid.
2. **Block X deployment fixed before any valid run.**
   - Sock Shop's 2023 manifest uses unpinned `redis:alpine` and `mongo` images. Current Redis could not
     write its snapshots on the read-only root filesystem and refused writes, so sessions failed and
     front-end crashed every few minutes. MongoDB 8 no longer speaks the legacy protocol of the 2017
     Java services, so every cart and order call failed.
   - The first 4 runs were invalid or incomplete because of this. They are kept in
     `results-aws-x/excluded-broken-app/` and are not analysed.
   - Fix (2026-12-07 07:19 UTC):
     - session-db runs with `--save "" --appendonly no`;
     - carts-db and orders-db are pinned to `mongo:3.4`;
     - image digests are in `results-aws-x/sockshop-version.txt`;
     - `scripts/aws/deploy-sockshop.sh` (commit 8d57bee) applies the same fix.
   - Block X then started again from its first run. No test or analysis changed.
3. **Mixed-model optimiser corrected after the results (2026-12-08).**
   - The registered model, RR difference ~ 1 + (1 | victim) fitted by REML, is unchanged. The
     optimiser in `analysis/victims.py` changed from L-BFGS to Powell's method.
   - With L-BFGS, statsmodels returned wrong intercepts whenever the victim variance was estimated at
     zero, for example 0.00 for R3, whose paired mean is −0.06. It returned no interval for X5. The
     warnings were suppressed, so this went unnoticed. With Powell's method, every estimate equals the
     paired mean, as it must in this balanced design.
   - Corrected rows are R3, R4, R5, N1, X4 and X5 above. No registered test uses the mixed model, so
     no outcome changed. R5's interval still includes 0.
   - The same fix changed one figure in the VM study, the loss contrast, from +0.17 [0.04, 0.29] to
     +0.20 [0.06, 0.35].
