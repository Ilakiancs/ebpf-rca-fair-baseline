# Confirmation run: pre-registration

Written 2026-12-06 11:41 +0530, before any run of this experiment.

## Why this run exists

In pilot 3, eBPF beat the best non-eBPF telemetry at 100 ms × 0.5 s delay bursts:

- **Arm level:** p = 0.010.
- **Exploratory metric:** `ebpf_srtt_max_us` against `ss_rtt_mean_ms`, p = 0.062.
- **Registered metric:** `ebpf_srtt_mean_us` failed.

This run tests the exploratory finding as a confirmatory hypothesis, after fixing two problems found
in pilot 3, and adds a faster-polling baseline.

## Changes from pilot 3

1. **No-drop burst toggle (`TOGGLE=change`).** A single netem with `limit 100000` is switched between
   100 ms and 0 ms, so bursts no longer drop queued packets.
2. **Burst period 7 s.** Pilot 3 used 10 s, in step with the kubelet's 10 s liveness probes.
3. **1 s polling baseline.** `ss` is also polled every 1 s and summarised per 5 s window as
   `ss1_rtt_mean_ms` (mean of samples) and `ss1_rtt_max_ms` (max of samples).

## Faults

`bdelay:100x0.5` and `bdelay:100x0.25`: 100 ms delay for 0.5 s or 0.25 s, every 7 s, for 90 s.
Victims are the same 4 services, with 4 repeats each: 32 runs.

## Primary test

The statistic is single-metric reciprocal rank of the victim, under scorer v3 (unchanged).

- **H1:** `ebpf_srtt_max_us` > `ss_rtt_mean_ms` (5 s polling).
  - One-sided paired Wilcoxon signed-rank over all 32 runs, both levels pooled. Confirmed if p < 0.05.

## Secondary tests

Each is a one-sided paired Wilcoxon over all 32 runs, reported without correction and labelled secondary.

- **H2:** `ebpf_srtt_max_us` > `ss1_rtt_max_ms` (1 s polling, best case for polling).
- **H3:** arm "E eBPF" > arm "A0+K+S+S1 (no eBPF, fast polling)".

## Interpretation, fixed in advance

| H1 | H2 | Meaning |
| --- | --- | --- |
| holds | holds | eBPF earns its keep on sub-second transients, even against 1 s polling |
| holds | fails | eBPF's edge is a polling-rate effect: faster polling closes the gap, at its own cost |
| fails | (any) | The pilot 3 effect does not replicate; the paper reports a negative result |
