# Do You Need eBPF for Microservice Root-Cause Analysis?

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24889682.svg)](https://doi.org/10.5281/zenodo.24889682)

Code, data and pre-registrations for the paper *Do You Need eBPF for Microservice Root-Cause Analysis?
A Fair-Baseline Study of Kernel Telemetry Sources* (Ilakian Puvanendra, 2026). The paper is in
[`paper/main.pdf`](paper/main.pdf).

The study asks whether eBPF kernel telemetry helps a root-cause ranker find a faulty service once the
baseline is the best telemetry that needs no eBPF: PSI, cgroup `cpu.stat`, per-namespace TCP counters and
`ss` polling. Every source is recorded in every run, so each telemetry arm is a column subset of one dataset
and all arms are ranked by the same method.

**Main results.**

- **Steady faults: eBPF's kernel state is available without it.** For CPU contention and packet loss, PSI
  and the per-namespace retransmit counter matched or beat eBPF in every setting: a single-node VM, a
  two-node x86 cluster, changing load and a second application (Sock Shop). For memory and I/O pressure,
  PSI matched eBPF's off-CPU metrics under our ranker and RCD. For steady delay, polled mean socket RTT
  was the best single signal on Online Boutique, but on native hardware the 5 s polling arm fell behind
  eBPF because its noisy maximum diluted the mean.
- **Transients: eBPF's value is resolution, and fast polling matches it.** eBPF localised sub-second delay
  bursts clearly better than 1 s polling with `ss` (pre-registered, replicated on the cluster), but not on
  Sock Shop, where the victim's callers showed the same delay. A netlink (sock_diag) poller that read only
  sockets with new data every 100 ms matched eBPF in a pre-registered test on eight victims; once per
  second it did not.
- **Cost depends on the node.** Kernel counters cost almost nothing. By default all network namespaces
  share one TCP hash table, so every socket poll walks it once per pod; setting
  `net.ipv4.tcp_child_ehash_entries` before pods start cut the poller's cost per pod about 100-fold. With
  it, the 100 ms poller cost as much as a CO-RE eBPF collector at about 16 pods without extra traffic,
  48 pods at 8,000 and 114 pods at 32,000 requests per second; below that it was cheaper (6 times at 14
  pods and 32,000 requests per second), above it dearer (up to 6.9 times at 414 pods).
- **Fragile comparisons.** Adding metrics to a max-over-metrics ranker can hide a perfect signal
  (telemetry dilution). The scorer, and for memory and I/O faults the ranker, can change which source
  looks better.

Across all 15 experiments, 33 of 41 registered tests held; the paper reports the 8 that failed.
[`paper/EMPIRICAL_STANDARDS.md`](paper/EMPIRICAL_STANDARDS.md) maps the paper to the ACM SIGSOFT
Empirical Standards for experiments and benchmarking.

A separate pre-registered pilot (56 runs) asked whether naming the *culprit* of CPU contention, not just the
victim, needs eBPF. In the scenario that decided it, a method using only `/proc` and cgroup files named the
culprit in 16 of 16 runs, as did eBPF, at about twice eBPF's CPU cost. The culprits were synthetic and the victim
was given. The pilot's latency figures are too high because its requests came in groups; see the correction in
[`results-aws-culprit/RESULTS.md`](results-aws-culprit/RESULTS.md).

A pre-registered follow-up (88 runs) tested whether the best pod to freeze differs between p99 and mean latency, as
that pilot had suggested. It does not hold: on average, the same pod was the better one for both, in each of the eight
services. The study is not part of the paper; see [`results-aws-action/RESULTS.md`](results-aws-action/RESULTS.md).

## Repository layout

| Path | Contents |
| --- | --- |
| `collector/` | `collector.py` (records every source every 5 s; VM), `collector2.py` (1 s rows; AWS), `kernel_probes.bt` (bpftrace probes), `core/` (CO-RE libbpf collector and netlink `sock_diag` poller), `overhead_load.py` (cost experiments) |
| `faults/inject.sh` | Noisy-neighbour, in-container CPU stress, NetEm delay/loss and delay/loss bursts |
| `scripts/` | VM setup, application deployment, experiment runners (`run_pilot.sh`, `run_overhead.sh`, `run_overhead2.sh`) |
| `scripts/aws/` | AWS testbed: `cluster.sh` (launch, set up, fetch, tear down), `run_cluster.sh` (multi-node runner), `deploy-sockshop.sh`, `prep_fast.sh`, `run_scale.sh`, `run_traffic.sh`, `run_costfast.sh` |
| `analysis/` | Ranker and scorers (`analyze.py`), single-metric ranking, paired tests, other rankers (`baselines.py`), AWS analysis (`aws.py`, `aws_delay_metrics.py`, `aws_burst_samples.py`), cost analysis (`overhead.py`, `overhead2.py`, `scaling.py`, `scaling_explore.py`, `traffic.py`, `costfast.py`), faster polling (`fastpoll.py`, `fastpoll_explore.py`, `activepoll.py`, `activepoll_explore.py`) |
| `results*/` | Raw data: one folder per run with `metrics.csv`, `label.json` and logs |
| `results-*/PREREG.md` | Pre-registrations, written before the first run of each experiment |
| `paper/` | LaTeX source; `make_figs.py` regenerates every figure and table from the data; `EMPIRICAL_STANDARDS.md` |
| `RESULTS.md` | Lab notebook: results of each experiment in the order they were run |

| Experiment | Data | Runs |
| --- | --- | --- |
| CPU contention (RQ1, RQ4) | `results/` | 52 |
| Steady network faults (RQ1, RQ4) | `results-net/` | 48 |
| Burst pilot (RQ2) | `results-burst/` | 48 |
| Burst confirmation, pre-registered (RQ2) | `results-confirm/` | 32 |
| Cost of each source, pre-registered (RQ3) | `results-overhead/` | 30 |
| Cost experiment 2: netlink poller and CO-RE collector, pre-registered (RQ3) | `results-overhead2/` | 80 |
| Replication on a two-node x86 cluster, pre-registered (RQ1, RQ2) | `results-aws/` | 72 |
| Same, under changing load (RQ1, RQ2) | `results-aws-ns/` | 48 |
| Memory, I/O and culprit faults (RQ1) | `results-aws-new/` | 48 |
| Second application, Sock Shop (RQ1, RQ2) | `results-aws-x/` | 48 |
| Cost scaling with pod count, registered on [OSF](https://doi.org/10.17605/OSF.IO/KRXQT) (RQ3) | `results-aws-scale/` | 96 |
| Cost against traffic, and shared versus per-namespace TCP hash tables, pre-registered (RQ3) | `results-aws-traffic/` | 108 |
| Polling every 100 ms to 1 s against eBPF on delay bursts, pre-registered (RQ2) | `results-aws-fast/` | 32 |
| Active-only polling (sockets with new data) against eBPF, eight victims, pre-registered (RQ2) | `results-aws-active/` | 80 |
| Cost of 100 ms polling against eBPF across pods and traffic, pre-registered (RQ3) | `results-aws-costfast/` | 108 |
| Pilot: naming the culprit with and without eBPF, pre-registered (RQ1) | `results-aws-culprit/` | 56 |
| Follow-up, not in the paper: does the best pod to freeze change with the latency goal? Pre-registered | `results-aws-action/` | 88 |

The AWS results are summarised in [`results-aws/RESULTS.md`](results-aws/RESULTS.md), with every
deviation from the plan.

Runs flagged invalid (failed injection or a container restart) are kept, with `"valid": false` in
`label.json`, and skipped by the analysis.

## Reproducing the figures and tables

Needs Python 3 with numpy, pandas, scipy and matplotlib, and [tectonic](https://tectonic-typesetting.github.io/)
for the PDF.

```bash
cd paper && python3 make_figs.py && tectonic -X compile main.tex
```

```bash
python3 analysis/overhead.py results-overhead --tex paper/tables/overhead.tex
```

## Re-running the experiments

The testbed is a [Lima](https://lima-vm.io/) VM (Ubuntu 24.04, 6 vCPU, 10 GiB) running k3s, Online Boutique
v0.10.7 with 30 simulated users, bpftrace and stress-ng. The scripts were run on an Apple-silicon Mac, where
the application's x86 images run under Rosetta; on an x86 Linux host the same scripts should work in any VM
with a 6.x kernel and cgroup v2.

```bash
./scripts/setup-vm.sh
```

```bash
limactl shell ebpf-pilot -- sudo /pilot/scripts/deploy-app.sh
```

Each experiment takes 2–3.5 hours and is resumable: run the same command again to skip finished runs.

```bash
limactl shell ebpf-pilot -- sudo /pilot/scripts/run_pilot.sh
```

```bash
limactl shell ebpf-pilot -- sudo env PILOT=net /pilot/scripts/run_pilot.sh
```

```bash
limactl shell ebpf-pilot -- sudo env PILOT=burst /pilot/scripts/run_pilot.sh
```

```bash
limactl shell ebpf-pilot -- sudo env PILOT=confirm /pilot/scripts/run_pilot.sh
```

```bash
limactl shell ebpf-pilot -- sudo /pilot/scripts/run_overhead.sh
```

### On AWS

The replication used two `c6i.xlarge` instances and the scaling test one `c6i.2xlarge` (ap-south-1,
Ubuntu 24.04). `scripts/aws/cluster.sh` needs the AWS CLI, an EC2 key pair and a security group named
after `KEY` (default `ebpf-research`); see the comments at its top.

```bash
scripts/aws/cluster.sh up 2 && scripts/aws/cluster.sh setup
```

On the first node, as root, `BLOCK=R /pilot/scripts/aws/run_cluster.sh` runs one block (R, N, F, X, P or Q;
X needs `deploy-sockshop.sh` first, P needs `prep_fast.sh`). Then copy the results back and stop paying:

```bash
scripts/aws/cluster.sh fetch && scripts/aws/cluster.sh down
```

```bash
python3 analysis/aws.py . && python3 analysis/aws_tex.py .
```

For the scaling test, launch one larger node with room for 500 pods, run `scripts/aws/run_scale.sh` on it
as root, fetch `results-aws-scale/`, and analyse it:

```bash
TYPE=c6i.2xlarge K3S_SERVER_ARGS="--kubelet-arg=max-pods=500 --kube-controller-manager-arg=node-cidr-mask-size=22" scripts/aws/cluster.sh up 1
```

```bash
python3 analysis/scaling.py results-aws-scale --tex paper/tables/scaling.tex && python3 analysis/scaling_explore.py results-aws-scale results-overhead2
```

The traffic and hash-table test uses a node of the same type. Run `scripts/aws/run_traffic.sh` on it as
root, fetch `results-aws-traffic/`, and analyse it; the results and deviations are in
[`results-aws-traffic/RESULTS.md`](results-aws-traffic/RESULTS.md):

```bash
python3 analysis/traffic.py results-aws-traffic --tex paper/tables/traffic.tex
```

The faster-polling block (RQ2, Block P) runs on a two-node cluster as above. On the first node, as root, run
`scripts/aws/prep_fast.sh` (per-namespace TCP hash tables, then every pod recreated) and then
`BLOCK=P /pilot/scripts/aws/run_cluster.sh`; the collector starts the 100 ms sock_diag poller itself.
Fetch, tear down and analyse; the results and deviations are in
[`results-aws-fast/RESULTS.md`](results-aws-fast/RESULTS.md):

```bash
python3 analysis/fastpoll.py . --tex paper/tables/fastpoll.tex
python3 analysis/fastpoll_explore.py . > results-aws-fast/explore.txt
```

The active-only polling block (RQ2, Block Q) runs the same way, with `OUT=/pilot/results-aws-active` for
`prep_fast.sh`, `VICTIMS` set to the eight victims for `place.sh`, and `BLOCK=Q` for the runner. The
results and deviations are in [`results-aws-active/RESULTS.md`](results-aws-active/RESULTS.md):

```bash
python3 analysis/activepoll.py . --tex paper/tables/activepoll.tex
python3 analysis/baselines.py results-aws-active --aws --window 1 --arms E,SD100,SDA100
python3 analysis/activepoll_explore.py .
```

The cost block for 100 ms polling (RQ3, Block S) runs on one `c6i.2xlarge` node set up as for the
scaling test, with `scripts/aws/run_costfast.sh` as root; it sets the per-namespace hash tables before any
pod exists. The results and deviations are in
[`results-aws-costfast/RESULTS.md`](results-aws-costfast/RESULTS.md):

```bash
python3 analysis/costfast.py results-aws-costfast --tex paper/tables/costfast.tex
```

The culprit pilot runs on one `c6i.2xlarge` node set up as in the replication. As root on the node, run
`scripts/aws/run_culprit.sh gates`, then `scripts/aws/run_culprit.sh run`; fetch, tear down and analyse:

```bash
python3 analysis/culprit.py results-aws-culprit --tex paper/tables/culprit.tex
```

## Citation

The code and data are archived on Zenodo at
[doi:10.5281/zenodo.24889682](https://doi.org/10.5281/zenodo.24889682); this DOI always resolves to
the latest version. See [`CITATION.cff`](CITATION.cff), or use GitHub's "Cite this repository" button.

## License

Code is released under the MIT License (see [`LICENSE`](LICENSE)). The data and the paper are released
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
