# Overhead experiment: pre-registration

Written 2026-12-06 13:51 +0530, before the first full run. A 20 s-per-mode smoke run
(results/smoke/overhead) was used only to check that the scripts work.

## Question

What does each telemetry source cost to run, on the same testbed and workload as the localisation study?
The paper compared the information in each source; this measures its price.

## Design

- No fault. Online Boutique with the load generator at 30 users, as in all other experiments.
- Five modes, each run alone by `collector/overhead_load.py`, polling every pod as the collector does:
  `none` (idle baseline), `counters` (cgroup files, PSI, netns snmp/dev, every 5 s), `ss5` (`ss` every 5 s),
  `ss1` (`ss` every 1 s), `ebpf` (bpftrace kernel_probes.bt with the collector's userspace map handling).
- 6 repeats × 5 modes = 30 runs of 120 s, in randomised blocks (each block runs every mode once), 15 s settle.
- `kernel.bpf_stats_enabled=1` for the whole experiment, so every mode runs under the same setting.

## Outcomes

Primary (descriptive, reported as mean and 95% t-interval over the 6 repeats, per mode):
1. **Source CPU**: (user + sys CPU seconds of the source and its child processes) / window, in % of one core.
   For `ebpf`, this is bpftrace plus the collector-side map parsing, during the measured window only.
2. **In-kernel BPF CPU** (`ebpf` only): sum of BPF program run_time_ns / window, in % of one core,
   and BPF program invocations per second.

Secondary:
3. Node CPU busy fraction, difference from `none` (Welch t-test, two-sided, per mode; uncorrected).
4. Frontend latency p50 and p99 from the curl probe, difference from `none` (Mann-Whitney U over per-run values).

## Known limits, stated in advance

- run_time_ns covers BPF program bodies only; kprobe/tracepoint dispatch cost outside the program is not included,
  and enabling bpf_stats itself adds a small per-invocation cost. Reported as such.
- One 6-vCPU VM under Rosetta for the app; absolute numbers are testbed-specific. Relative order is the result.
- Node busy fraction and latency are noisy under a live load generator; small differences may be undetectable.
