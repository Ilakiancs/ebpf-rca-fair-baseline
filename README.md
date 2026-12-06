# Pilot: do eBPF kernel signals tell us anything PSI doesn't?

Two-week go/no-go check for the paper "What eBPF kernel signals add to microservice root cause analysis".
It runs a small version of the study on one laptop VM before committing months to the full version.

**The question:** when one Online Boutique service is degraded by CPU contention, does adding eBPF
run-queue latency help a standard root cause ranker find that service, beyond application metrics
and the kernel's cheap counters (PSI, `cpu.stat` throttling)?

**Go** if, on noisy-neighbour faults, the eBPF arm finds the faulty service more often than the
PSI arm, or at a lower fault level. **Rethink** if every arm scores the same: the full study would
then need subtler faults (mild intensities, combined faults) to say anything new.

## What it runs

| Part | File | What it does |
| --- | --- | --- |
| VM | `lima/ebpf-pilot.yaml.tmpl`, `scripts/setup-vm.sh` | Ubuntu 24.04 VM (6 CPUs, 10 GiB) with k3s, bpftrace, stress-ng |
| App | `scripts/deploy-app.sh` | Latest Online Boutique release plus its Locust load generator (30 users) |
| Collector | `collector/collector.py`, `collector/kernel_probes.bt` | Every 5 s, per pod: CPU, memory, network, PSI, throttling, and eBPF run-queue latency |
| Faults | `faults/inject.sh` | `cpu`: stress inside the service's container. `neighbor`: stress pinned to the service's CPU, from outside the pod |
| Runner | `scripts/run_pilot.sh` | 4 services × 4 `neighbor` levels (25%, 50%, 1 and 3 full workers) × 3 repeats, plus one `cpu` control run per service = 52 runs in random order, about 3.5 hours; resumable |
| Analysis | `analysis/analyze.py` | Ranks services per arm (BARO-style robust z-score), reports AC@1, AC@3, MRR and which signals moved |

Telemetry arms, as in the proposal:

| Arm | Metrics |
| --- | --- |
| A0 app only | `cpu_usage`, `mem_bytes`, `net_rx_bps`, `net_tx_bps` (what cAdvisor reports) |
| A1 + cheap counters | A0 + `psi_cpu_some`, `psi_cpu_full`, `psi_mem_some`, `psi_io_some`, `throttled_frac` |
| A2 + eBPF | A0 + `runq_mean_us`, `runq_max_us`, `runq_slow_per_s` (waits over 1 ms), `runq_wait_per_s` |
| A3 eBPF only | the four eBPF metrics |

## Steps

Needs about 15 GB free on the Mac.

```bash
./scripts/setup-vm.sh
```

```bash
limactl shell ebpf-pilot -- sudo /pilot/scripts/deploy-app.sh
```

Smoke test first, one service, about 20 minutes:

```bash
limactl shell ebpf-pilot -- sudo env SERVICES=currencyservice REPEATS=1 /pilot/scripts/run_pilot.sh
```

Full pilot, about 3.5 hours (keep the Mac awake). If it stops, run the same command again: finished runs are skipped:

```bash
limactl shell ebpf-pilot -- sudo /pilot/scripts/run_pilot.sh
```

```bash
limactl shell ebpf-pilot -- python3 /pilot/analysis/analyze.py /pilot/results
```

Results land in `results/` on the Mac too (the folder is shared with the VM): one folder per run
with `metrics.csv`, `label.json` and logs, plus `summary.csv` and `signals.csv` after analysis.

To stop the VM: `limactl stop ebpf-pilot`. To delete it and its disk: `limactl delete ebpf-pilot`.

## Pilot shortcuts (fixed in the full study)

- **One node, arm64, in a VM.** Overhead numbers from here are not publishable; the full study uses
  3–4 dedicated x86 cloud nodes. Diagnostic comparisons between arms are still meaningful.
- **One eBPF signal group** (scheduler run-queue latency). The full study adds network, block I/O,
  lock-wait and memory-reclaim probes.
- **BARO-style ranker written here**, not RCAEval's own implementation. The full study exports
  RCAEval-format cases and runs its baselines unchanged.
- **Application metrics are container-level only.** Online Boutique exposes no request metrics, so
  A0 has no latency; the full study adds trace-derived latency.
- **Faults are injected directly** (cgroup + stress-ng + taskset) instead of Chaos Mesh, to keep the
  VM small. The `cpu` fault matches Chaos Mesh StressChaos; `neighbor` has no Chaos Mesh equivalent.

## Known risks to check during the smoke test

- **arm64 images:** if a pod shows `exec format error`, that Online Boutique image has no arm64 build.
- **Preempted tasks:** `kernel_probes.bt` treats `prev_state` 0 or `0x100` as still runnable
  (6.x kernels report preemption as `TASK_REPORT_MAX`). `setup-vm.sh` prints the `prev_state` field;
  if `runq_*` values stay near zero under the `cpu` fault, this test is the first suspect.
- **Rosetta memory overhead:** with upstream limits, cartservice (.NET) was OOM-killed every few minutes.
  `deploy-app.sh` raises its limits to 600m / 512Mi on arm64, and the memory limits of currencyservice (which grows about 2 MiB per run), paymentservice and adservice. `run_pilot.sh` marks a run invalid
  (`"valid": false` in `label.json`) if injection fails or any container restarts, and `analyze.py` skips it.
  The first full attempt, lost to this, is kept in `results/attempt1-cartservice-oom/`.
- **Overloaded VM:** if the load generator itself starves, lower `USERS` in `deploy-app.sh`.
