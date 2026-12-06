# Bursty-fault pilot: pre-registration

Written 2026-12-06 08:22 +0530, before any run of this pilot.

## Question

Does eBPF beat the best free kernel sources when faults are brief bursts that 5-second snapshot polling can miss?

## Faults

netem on the victim pod's eth0, switched on for a short burst at the start of every 10-second period,
for the whole 90-second fault window.

| Level | Meaning |
| --- | --- |
| `bdelay:20x1` | 20 ms delay, 1 s on per 10 s |
| `bdelay:100x1` | 100 ms delay, 1 s on per 10 s |
| `bdelay:100x0.5` | 100 ms delay, 0.5 s on per 10 s |
| `bloss:10x1` | 10% loss, 1 s on per 10 s (control) |

Victims are the same 4 services, with 3 repeats each: 48 runs in total.

## Primary comparison

Primary metrics are single-metric AC@1 and MRR with scorer v3: median robust z with a noise floor,
the same scorer used in pilot 2. The comparison is:

- **Bursty delay:** `ebpf_srtt_mean_us` against `ss_rtt_mean_ms`.
- **Bursty loss:** `ebpf_rtx_per_s` against `tcp_retrans_per_s`.

Arm-level results (`analysis/analyze.py`) are reported as secondary, because pilot 2 showed that
aggregating over many metrics dilutes the signal.

## Predictions

1. **Bursty delay:** `ebpf_srtt_mean_us` beats `ss_rtt_mean_ms` on MRR at every delay level, with the
   largest gap at 100 ms for 0.5 s. Reason: `ss` samples once per 5 s and usually misses a 0.5–1 s burst,
   while eBPF averages over every received segment.
2. **Bursty loss (control):** the two retransmit metrics are identical. Both are cumulative counts.

## Decision rule

- **eBPF wins:** prediction 1 holds at 2 or more of the 3 delay levels, with an MRR gap of at least 0.15.
  The paper then gets a positive result: eBPF earns its keep on sub-interval transients.
- **Otherwise:** the negative result is broadened to bursty faults.
