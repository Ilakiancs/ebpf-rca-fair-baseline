# ACM SIGSOFT Empirical Standards: checklist

The paper follows the General Standard and the standards for **Experiments** and **Benchmarking**
(Ralph et al., *Empirical Standards for Software Engineering Research*, arXiv:2010.03525; checklists from
github.com/acmsigsoft/EmpiricalStandards, checked 2026-12-09). Each essential attribute is listed with
where the paper or repository meets it. Section numbers refer to `paper/main.tex`.

## General Standard (essential)

| Attribute | Where |
| --- | --- |
| States a purpose, problem or research question | §1, RQ1–RQ4 |
| Explains why it is important | §1, first three paragraphs |
| Defines jargon, acronyms and key concepts | §2; Tables 1 and 3; AC@1 and MRR in §3.4 |
| Names the methodology | §3: controlled experiments and benchmarking (cost runs) |
| Methodology appropriate for the purpose | §3, within-run comparison of sources (Figure 1) |
| Describes what, where, when and how data were collected | §3.1–3.3, Table 2; dates and machines in each `results-*/RESULTS.md` |
| Describes how the data were analysed | §3.4–3.5; `analysis/` |
| Presents results that address the research questions | §4.1–4.4, Findings 1–4 |
| Enumerates and validates assumptions of statistical tests | §3.5 "Tests": Wilcoxon (no normality), mixed models, Welch with 3 runs per cell (normality not checkable; stated) |
| Discusses implications | §5, Table 12 |
| Discloses all major limitations | §6 |
| Clear conclusions linked to the research questions | §8; Findings 1–4 |
| Contributes to the body of knowledge | §1 contributions; §7 |
| Language not misleading | Exploratory, secondary and registered results are labelled throughout |
| Acknowledges risks, harms or burdens | Acknowledgments: no human participants or personal data |
| Visualisations not misleading | Figures 2 and 3 show 95% Wilson intervals and a 0–1 axis |

## Experiments (essential)

| Attribute | Where |
| --- | --- |
| States formal hypotheses | Registered tests in Tables 2, 5 and 6 and §4.2–4.3; full text in each `PREREG.md` |
| Two-sided hypotheses, or justifies one-sided ones | §3.5: one-sided only where a mechanism or earlier experiment predicted the direction; each registration states it |
| Dependent variables and their measurement | §3.4 (reciprocal rank, AC@1, MRR); §4.3 (CPU time in % of one core, BPF run time) |
| Independent variables and how they are manipulated | Telemetry arm (Table 3); fault type and level (Table 2); pods, traffic, polling interval, kernel setting (§4.3) |
| Extraneous variables and how they are controlled | §3 and §3.5: all arms from the same runs; constant load except Block N; cool-downs; randomised order |
| Justifies sample size | §3.5 "Controls and power": set by budget, with the minimum detectable effect at 12, 24 and 80 runs |
| Relates the phenomenon to experimental constructs | §2 and Table 1 (which kernel state each source reads); §4.1 mechanisms |
| Research design and protocol | Table 2; §3.2; run timeline in the Table 2 caption; runners in `scripts/` |
| Random assignment and how random numbers were generated | §3.5: randomised order, fixed seed on the cluster (`shuf --random-source`, seeds in the runners) |
| Describes experimental objects | §3.1: Online Boutique v0.10.7, Sock Shop; victims and languages |
| Justifies selection of objects; object–treatment confounds | §3.1 (open, two of the three RCAEval systems); §4.2 (Sock Shop caller propagation) and §6 |
| Design appropriate for the research questions | §3, within-run comparison |
| Incentives and participants | Not applicable: no human participants |
| Distribution-appropriate statistics; justifies tests | §3.5 |
| Effect sizes with confidence intervals | Mixed-model estimates with 95% intervals (Table 5; §4.1–4.2); cost ratios with 95% intervals (§4.3) |
| Discusses construct, conclusion, internal and external validity | §6, one paragraph each |
| Discusses alternative interpretations | §4.1 (delay sampling), §4.2 (pollers sampling at different moments; idle sockets), §4.4 (dilution as signal, not only noise) |
| Supplementary material | Repository and Zenodo: runners, raw data, analysis scripts, pre-registrations |

## Benchmarking (essential), for the cost runs

| Attribute | Where |
| --- | --- |
| Justifies the benchmark | §3.1 (applications); §4.3 (same workload as the fault runs, no faults) |
| Setup in enough detail for replication | §3.1, Table 2; node types, kernel and k3s versions; `scripts/aws/` |
| Workload or usage profile | 30 Locust users; fortio keep-alive load at stated rates; idle `pause` pods (§3.1, §4.3) |
| Lets configurations compete on their merits | §4.3: production-style poller and CO-RE collector replaced the first implementations; kernel setting tested both ways |
| Stability via repetitions and duration | 3–6 runs of 60–120 s per cell, randomised (Table 2; §4.3) |
| Construct validity of the benchmark | §6 "Construct validity" (CPU time only; BPF run time excludes dispatch; idle pods hold no sockets) |
| Supplementary materials | `results-overhead*/`, `results-aws-scale/`, `results-aws-traffic/`, `results-aws-costfast/` |
| Usable form for independent replication | `collector/overhead_load.py`, `scripts/aws/run_*.sh`, `analysis/*.py` |
| Reports problems with benchmark runs | Each `RESULTS.md` "Deviations" section; host load in cost experiment 1 noted in the data |

## Desirable attributes also met

Pre-registration of hypotheses and design (Table 2); deviations between design and execution (each
`RESULTS.md`); clear separation of registered, secondary and exploratory results; replication on a
second platform and application (§4.1–4.2); open-source benchmarks; roles of the researchers
(Acknowledgments); recommendations for practice (Table 12).

## Not met

- No independent replication by others.
- No visualisation of full data distributions for every comparison (paired tables and Wilson
  intervals instead).
- No power analysis before data collection; sensitivity is reported after the fact.
