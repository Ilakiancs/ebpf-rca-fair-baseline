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
| N, non-stationary load | `results-aws-ns/` | 48 | 47 | 1 run with a real restart; its rerun comes after Block X |
| F, new faults | `results-aws-new/` | 48 | 48 | |
| X, Sock Shop | `results-aws-x/` | 48 | *pending* | see Deviations |

## Primary family: Block R (Holm over R1–R5, α = 0.05, 5 s windows)

RR is the mean reciprocal rank of the victim.

| | Contrast | n | RR a | RR b | Diff. | p (Holm) | Mixed model diff. [95% CI] | Leave-one-victim-out max p | Outcome |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R1 | neighbour: K not worse than E | 24 | 1.00 | 0.96 | +0.04 | 5.5e-6 | +0.04 [−0.04, 0.12] | 2.4e-5 | **holds** |
| R2 | loss: K not worse than E | 12 | 0.81 | 0.48 | +0.33 | 0.0010 | +0.33 [0.09, 0.58] | 0.0020 | **holds** |
| R3 | delay: S not worse than E | 12 | 0.61 | 0.67 | −0.06 | 0.25 | 0.00 [−0.10, 0.10] | 0.45 | **fails** |
| R4 | bursts: E better than A0+K+S+S1 | 24 | 0.81 | 0.53 | +0.28 | 0.0027 | +0.23 [0.08, 0.38] | 0.012 | **holds** |
| R5 | bursts: `ebpf_srtt_max_us` better than `ss1_rtt_max_ms` | 24 | 0.76 | 0.56 | +0.20 | 0.034 | +0.14 [−0.06, 0.33] | 0.16 | **holds** (not robust to victim) |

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

## Secondary (uncorrected)

### Block N: the same contrasts under non-stationary load

The load generator ran 1 to 3 replicas (30 users each), changed at random every 60–180 s
(`load.log` in each run).

| | Contrast | n | RR a | RR b | Diff. | p | Mixed model [95% CI] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| N1 | neighbour: K vs E | 15 | 1.00 | 0.97 | +0.03 | 8.1e-5 | 0.00 [−0.10, 0.10] |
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

Pending. Block X is running at the time of writing.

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
  - The delay result therefore depends on load stability. eBPF's in-kernel RTT is the steadier source
    there.
- In Block R, `ss1_rtt_mean_ms` alone ranked the delay victim first in all 12 runs, and
  `ss_rtt_mean_ms` alone came out above `ebpf_srtt_mean`. The polled RTT metric carries the
  steady-delay signal. R3's shortfall comes from the S arm as a whole, where the other socket metrics
  dilute it. This is exploratory and was not tested.

### RCAEval rankers (1 s rows)

Produced by `analysis/baselines.py <block> --aws` (BARO, N-Sigma, ε-Diagnosis, CIRCA, PC-PageRank;
RCAEval 1.12.3), then `analysis/aws_generality.py`, which writes `aws_generality.csv`. RCD needs a
separately patched causal-learn and was not run. All p-values are two-sided Wilcoxon, uncorrected.

- **Overall accuracy.** Most methods are weak at 1 s. BARO's AC@1 is 0.12–0.38 in every condition of
  Blocks R and N, whatever the arm.
- **Steady CPU, loss and culprit (R1, R2, N1, N2, F3).** No method found eBPF significantly better.
- **Delay (R3).** Mixed. BARO favoured S (p = 0.035) and ε-Diagnosis favoured E (p = 0.018).
- **Bursts (R4, N4).** N-Sigma and ε-Diagnosis favoured E over A0+K+S+S1 in both blocks (p ≤ 0.008).
  BARO favoured the arm without eBPF in R (p = 0.0004).
- **Memory and I/O (F1, F2).** E+ was clearly better than K+ under BARO, N-Sigma and, for I/O, CIRCA:
  AC@1 0.88–1.00 against 0.19–0.44, p ≤ 0.005.
  - In the K+ arm these methods rank near-constant PSI `cpu.full` columns of other services first. For
    example, N-Sigma's top column was a PSI CPU column in all 32 memory and I/O runs (`cpu.full` in 27).
    In 22 of them it belonged to another service.
  - Without a noise floor, small deviations of such columns get large scores. This is the dilution
    effect of the main study.
  - The F1/F2 equivalence therefore holds under our ranker (scorer v3) but is not robust to the ranker.

## Deviations from the plan

1. **Block N validity check (35 runs falsely flagged).**
   - The runner's restart check counted the load generator, whose replicas Block N changes on purpose.
     Scaling it made 35 runs look as if a container had restarted.
   - The check was fixed to leave the load generator out (commit 00bac48).
   - Comparing `pods.json` between consecutive runs found no real restart or move in 34 of the 35 runs.
     Those were relabelled valid, and each label keeps `original_valid`, `original_invalid_reason`
     and `revalidated`.
   - One run had a real restart. It is excluded and rerun after Block X, as the plan's rule for invalid
     runs says.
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
