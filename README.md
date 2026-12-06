# Do You Need eBPF for Microservice Root-Cause Analysis?

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24889682.svg)](https://doi.org/10.5281/zenodo.24889682)

Code, data and pre-registrations for the paper *Do You Need eBPF for Microservice Root-Cause Analysis?
A Fair-Baseline Study of Kernel Telemetry Sources* (Ilakian Puvanendra, 2026). The paper is in
[`paper/main.pdf`](paper/main.pdf).

The study asks whether eBPF kernel telemetry helps a root-cause ranker find a faulty service once the
baseline is the best telemetry that needs no eBPF: PSI, cgroup `cpu.stat`, per-namespace TCP counters and
`ss` polling. Every source is recorded in every run, so each telemetry arm is a column subset of one dataset
and all arms are ranked by the same method.

**Main results.** For CPU contention and for steady packet loss and delay, a non-eBPF interface matched or
beat eBPF. For delay bursts shorter than the polling interval, eBPF was clearly better, even against 1 s
polling, in a pre-registered experiment. Adding metrics to a max-over-metrics ranker can hide a perfect
signal (telemetry dilution).

## Repository layout

| Path | Contents |
| --- | --- |
| `collector/` | `collector.py` (records every source every 5 s), `kernel_probes.bt` (bpftrace probes), `overhead_load.py` (cost experiment) |
| `faults/inject.sh` | Noisy-neighbour, in-container CPU stress, NetEm delay/loss and delay/loss bursts |
| `scripts/` | VM setup, application deployment, experiment runners (`run_pilot.sh`, `run_overhead.sh`) |
| `analysis/` | Ranker and scorers (`analyze.py`), single-metric ranking, paired tests, cost analysis |
| `results*/` | Raw data: one folder per run with `metrics.csv`, `label.json` and logs |
| `results-*/PREREG.md` | Pre-registrations, written before the first run of each experiment |
| `paper/` | LaTeX source; `make_figs.py` regenerates every figure and table from the data |
| `RESULTS.md` | Lab notebook: results of each experiment in the order they were run |

| Experiment | Data | Runs |
| --- | --- | --- |
| CPU contention (RQ1, RQ3) | `results/` | 52 |
| Steady network faults (RQ2, RQ3) | `results-net/` | 48 |
| Burst pilot (RQ4) | `results-burst/` | 48 |
| Burst confirmation, pre-registered (RQ4) | `results-confirm/` | 32 |
| Cost of each source, pre-registered (RQ5) | `results-overhead/` | 30 |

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

## Citation

The code and data are archived on Zenodo at
[doi:10.5281/zenodo.24889682](https://doi.org/10.5281/zenodo.24889682); this DOI always resolves to
the latest version. See [`CITATION.cff`](CITATION.cff), or use GitHub's "Cite this repository" button.

## License

Code is released under the MIT License (see [`LICENSE`](LICENSE)). The data and the paper are released
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
