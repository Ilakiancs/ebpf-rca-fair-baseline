# Cost experiment 2: results

Analysed with `analysis/overhead2.py results-overhead2`. The script writes `summary.csv`, `tests.csv` and
`questions.csv`. All 80 runs completed and none had request errors.

## Deviation from the pre-registration

The pre-registration assumed a quiet host. During the first 8 runs (repeat 1 at 12 pods, 00:10–00:24
on 2026-12-07), an unrelated CPU-heavy analysis job (the RCAEval sweep) was running on the Mac that
hosts the VM. The pre-registered analysis uses all 80 runs.

**Sensitivity check.** The same analysis without those 8 runs gives the same conclusions, with no
test changing status. Q1 ratios move by at most 0.07.

## Pre-registered tests

Total source CPU is in % of one core, with the mean of 5 repeats. Tests are one-sided Welch tests,
Holm-corrected over the four.

| Test | Comparison | Pods | Cost (% of a core) | Holm p | Result |
| --- | --- | --- | --- | --- | --- |
| H1a | sockdiag1 < ss1 | 12 | 1.82 vs 4.65 | 3e-6 | confirmed |
| H1b | sockdiag1 < ss1 | 92 | 9.99 vs 24.5 | 7e-10 | confirmed |
| H2a | ebpf_core < ebpf | 12 | 1.12 vs 1.41 | 2e-4 | confirmed |
| H2b | ebpf_core < ebpf | 92 | 1.45 vs 1.79 | 1e-5 | confirmed |

## Q1: cost ratios against the CO-RE eBPF collector

Bootstrap 95% intervals.

| Ratio | 12 pods | 92 pods |
| --- | --- | --- |
| sockdiag1 / ebpf_core | 1.62 [1.36, 1.85] | 6.92 [6.67, 7.16] |
| sockdiag5 / ebpf_core | 0.36 [0.30, 0.41] | 1.47 [1.43, 1.51] |
| ss1 / ebpf_core | 4.15 [3.80, 4.53] | 16.9 [16.6, 17.2] |

## Q2: marginal cost per idle pod

In % of a core per pod.

| Mode | Cost per idle pod |
| --- | --- |
| ss1 | 0.25 |
| sockdiag1 | 0.10 |
| ss5 | 0.050 |
| sockdiag5 | 0.022 |
| ebpf | 0.0047 |
| ebpf_core | 0.0041 |
| counters | 0.0023 |

## Reading

- **Production-style polling narrows the gap to eBPF but does not close it.**
  - At 12 pods, 1 s polling over netlink still costs 1.6× the CO-RE collector.
  - At 92 pods it costs 6.9×, because it opens a namespace and dumps the host-wide socket table once
    per pod every poll.
- **Per-event cost is roughly constant.** Both eBPF collectors cost about the same per pod, at
  0.004–0.005% of a core, so their cost follows events, not pods.
- **5 s netlink polling is the cheapest RTT source at small pod counts** (0.36× eBPF). It loses that
  lead by 92 pods.
