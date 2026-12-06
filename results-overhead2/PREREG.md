# Cost experiment 2: pre-registration

Written 2026-12-07, before the first full run. A 15 s-per-mode smoke run of the new modes was used only
to check that the scripts work; its numbers are not part of the results.

## Question

The first cost experiment (`results-overhead/`) compared the collectors used in the localisation study:
`ss` forked every poll, and a bpftrace script whose user space maps every thread to a pod. Neither is how
a production agent would be built. This experiment adds a production-style implementation of each side
and asks whether the cost ranking still holds, and how cost grows with the number of pods.

- `sockdiag`: one long-running process that reads `tcp_info` over netlink sock_diag (the interface `ss`
  uses) from a socket opened once in each pod's network namespace. Same sockets and same RTT as `ss`
  (checked with `collector/core/validate.py` before this run: identical socket counts and RTT in 60 pod polls).
- `ebpf_core`: a compiled CO-RE program attached to stable tracepoints only (`sched_wakeup`,
  `sched_wakeup_new`, `sched_switch`, `tcp_probe`, `tcp_retransmit_skb`), aggregating per cgroup and
  per network namespace in per-CPU maps. Same events as `kernel_probes.bt` (validate.py, 60 s side by
  side: maxima, slow wake-ups and retransmits identical per pod; event counts and sums within 5%,
  median 1.5% lower).

## Design

- No fault. Online Boutique with the load generator at 30 users, as in all other experiments.
- Eight modes, each run alone by `collector/overhead_load.py`: `none`, `counters`, `ss5`, `ss1`,
  `sockdiag5`, `sockdiag1`, `ebpf` (bpftrace), `ebpf_core`.
- Two pod counts: the application alone (12 pods in the namespace), and the application plus 80 idle
  pods (`pause` containers, one network namespace and cgroup each, no traffic). Idle pods isolate the
  per-pod cost of each source from its per-event cost.
- 5 repeats. Each repeat runs both pod counts, in random order; within a pod count, the eight modes
  run in random order. 90 s per run, 10 s settle. 80 runs.
- `kernel.bpf_stats_enabled=1` throughout.

## Outcomes

Primary: **total source CPU**, in % of one core = (user + sys CPU of the source process and the Python
side that parses its output) / window, plus, for `ebpf` and `ebpf_core`, in-kernel BPF program run time /
window. Start-up (BPF load and attach, bpftrace compilation, pod discovery) is excluded for every mode.

Secondary: node busy fraction and frontend latency (p50, p99) minus `none`, as in the first experiment.

## Hypotheses and tests (fixed now)

Per pod count, mean and 95% t-interval over the 5 repeats. One-sided Welch t-tests; Holm correction over
the four tests H1a, H1b, H2a, H2b at alpha = 0.05.

- **H1** (a: 12 pods, b: 92 pods): `sockdiag1` costs less than `ss1`.
- **H2** (a: 12 pods, b: 92 pods): `ebpf_core` costs less than `ebpf` (bpftrace).

Reported without a directional hypothesis (we do not know the answer):

- **Q1**: the ratio `sockdiag1` / `ebpf_core` and `sockdiag5` / `ebpf_core` at each pod count, with a
  bootstrap 95% interval (resampling repeats). The first experiment found 1 s `ss` polling cost at least
  3.2 times as much as bpftrace; Q1 asks whether production implementations change that conclusion.
- **Q2**: the marginal cost per idle pod of each mode, (cost at 92 pods - cost at 12 pods) / 80.

## Known limits, stated in advance

- As in the first experiment, BPF run time covers program bodies only, not tracepoint dispatch.
- Idle pods add namespaces and cgroups but no sockets or scheduler events, so Q2 measures per-pod fixed
  cost, not cost under per-pod traffic.
- Netlink sock_diag dumps walk the host-wide TCP hash table once per namespace and address family, so
  `sockdiag` and `ss` kernel time grows with pods even when the pods have no sockets.
- One 6-vCPU VM; absolute numbers are testbed-specific.
