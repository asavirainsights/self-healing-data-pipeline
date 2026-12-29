<p align="center"><img src="docs/media/banner.png" alt="Self-Healing Data Pipeline: detect, diagnose, repair, verify, publish"></p>

<h1 align="center">Self-Healing Data Pipeline</h1>

<p align="center">
  <a href="https://github.com/asavirainsights/self-healing-data-pipeline/actions/workflows/tests.yml"><img src="https://github.com/asavirainsights/self-healing-data-pipeline/actions/workflows/tests.yml/badge.svg" alt="Test status"></a>
  <img src="https://img.shields.io/badge/python-3.11-3776ab" alt="Python 3.11">
  <img src="https://img.shields.io/badge/storage-SQLite-0f80cc" alt="SQLite">
  <img src="https://img.shields.io/badge/dashboard-Streamlit-ff4b4b" alt="Streamlit">
  <a href="https://github.com/asavirainsights/self-healing-data-pipeline/releases"><img src="https://img.shields.io/github/v/release/asavirainsights/self-healing-data-pipeline" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2e7d32" alt="MIT licence"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#experimental-results">Results</a> ·
  <a href="#dashboard">Dashboard</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="#limitations">Limitations</a>
</p>

A data pipeline that detects data faults, works out the probable cause, repairs what is safe to repair, and publishes only output that has passed independent checks. It runs offline on an ordinary laptop with Python and SQLite.

<p align="center"><img src="docs/media/demo.gif" width="480" alt="The dashboard detects, repairs and verifies a batch with two faults, then holds a batch with a missing column"></p>

<p align="center"><em>Two injected faults are repaired and verified. A batch without its amount column is held for a person.</em></p>

## Quick start

Windows with Python 3.11. Internet is needed only for the first command.

```powershell
git clone https://github.com/asavirainsights/self-healing-data-pipeline.git
cd self-healing-data-pipeline
.\setup.cmd
.\demo.cmd
.\selfheal.cmd dashboard
```

The demo processes clean files, injects faults and shows each one being detected, diagnosed, and repaired or held. The dashboard then shows the same batches at http://localhost:8502.

## Results at a glance

Measured in 230 controlled fault injections and 230 clean control batches (3,000 rows each, synthetic data):

| Question | Result |
|---|---|
| Faulty batches detected | 206 of 230 (89.6%) |
| False alarms on clean batches | 0 of 230 |
| Recovered automatically | 125 of 230 (54.3%); 125 of the 130 that were designed to be recoverable |
| Kept out of the output, or rolled back, because repair was unsafe | 81 |
| Missed | 24, all from five deliberately subtle variants |
| Mean time to recovery | 235 ms |
| Wrong rows in recovered batches, compared with the clean original | 0 |

![Outcome by mode](results/charts/outcomes_by_mode.png)

These figures describe this fault set. The faults were written by the same author as the detectors, so they do not predict performance on real incidents. See [results](docs/results.md) and [limitations](docs/limitations.md).

## Problem

Data pipelines often fail quietly. A producer renames a column, a job is retried and writes rows twice, or a file arrives half empty. A plain load job either crashes or loads the bad data. In the benchmark, such a job loaded wrong rows from 135 of 230 faulty batches.

## Motivation

Stopping at every problem is safe but leaves people to fix routine faults by hand. Repairing everything automatically is dangerous, because a wrong repair destroys information. This project explores the middle: repair when it is provably safe, otherwise hold the batch and explain why.

## Objectives

1. Detect schema, quality, volume and processing faults.
2. Diagnose causes with evidence that a person can check.
3. Recover automatically only within explicit safety limits.
4. Verify every result independently of the repair.
5. Measure all of this against known ground truth.

## Architecture

```mermaid
flowchart LR
    F[Incoming file] --> I[Ingest<br/>keep raw copy]
    I --> D[Detect<br/>schema, rules, statistics]
    D --> R[Diagnose<br/>root cause]
    R --> S{Safe to<br/>repair?}
    S -->|yes| C[Repair a copy]
    S -->|no| H[Hold or reject]
    C -->|check again| D
    C --> L[Load to staging<br/>retry on faults]
    L --> V{Verified?}
    V -->|yes| P[(Output)]
    V -->|no| B[Roll back]
    H --> A[(Incident history)]
    B --> A
    P --> A
    A --> W[Dashboard]
```

Details and design decisions: [docs/architecture.md](docs/architecture.md).

## Technology

Python 3.11, pandas, NumPy, SQLite, Streamlit with Altair, Matplotlib, PyYAML, psutil, pytest. No Docker, cloud service or API is needed.

## Key features

- **Data contract in YAML.** Schema and validation rules come from one file.
- **Damage isolation.** One corrupt line does not affect its neighbours.
- **Evidence-based diagnosis.** Side effects are attributed to their cause and do not raise extra incidents.
- **Repair and re-inspect loop.** Finds problems that a first repair exposes.
- **Staged loading** with rollback, limited retries and atomic publishing.
- **Idempotent processing.** The same content is loaded once, whatever the file name.
- **Crash recovery.** Batches interrupted by a killed process are rolled back at the next start.
- **Complete audit trail** of evidence, attempts, changed cells, removed rows and checks.
- **Operator release** for held batches that turn out to be genuine.

## Data flow

1. The raw file is copied unchanged, and its hash becomes the batch id.
2. Lines are parsed one by one; damaged lines are set aside.
3. Detectors report symptoms, and the classifier groups them into incidents.
4. The recovery engine repairs a working copy, or holds the batch.
5. Rows are written to staging in chunks. A fault removes partial output and triggers a retry.
6. Eleven checks run on the stored result, including a recount of the raw file.
7. The batch is published in one transaction.

## Failure detection

| Detector | Finds | Method |
|---|---|---|
| Ingestion | Unreadable files, corrupt lines | Defensive parsing |
| Schema | Added, missing, renamed, retyped columns | Comparison with the contract; names and values for renames |
| Rules | Nulls, types, dates, ranges, categories, duplicates | Rule registry driven by the contract |
| Statistics | Volume, missing share, duplicate share, numeric and category shifts | Moving average, z-score, IQR fences, total variation distance |

Statistical checks compare a batch with up to 20 recent accepted batches. Faulty batches do not enter this baseline.

## Root-cause analysis

Each cause in [config/root_causes.yaml](config/root_causes.yaml) lists its anchor signals, supporting signals, and the symptoms it explains. Structural causes are considered first. The evidence score is

```
(3 × anchor strength + Σ weight × strength of supporting signals present) / (3 + Σ weights of supporting signals)
```

It is a transparent score and not a calibrated probability.

## Recovery strategies

| Fault | Response |
|---|---|
| Exact duplicates | Remove copies, keep the first |
| Conflicting duplicates, invalid or corrupt rows | Quarantine |
| Convertible formats, known synonyms | Convert if there is exactly one lossless reading |
| Missing optional values | Fill with an explicit placeholder |
| Renamed column | Map it if the alias is approved, otherwise hold |
| Unexpected column | Leave it out of the output, keep it in the raw file |
| Temporary processing or storage fault | Roll back, wait, retry |
| Missing required column, abnormal volume, shifted distribution | Hold for a person |
| Unreadable file | Reject |

Limits and guarantees: [docs/recovery_strategies.md](docs/recovery_strategies.md).

## Experimental design

| | Compares |
|---|---|
| A | Clean data with and without protection |
| B | Faulty data without checks, and with detection only |
| C | The same files with self-healing |
| D | 5,000 to 100,000 records |
| E | Alternative recovery strategies and retry limits |

19 scenarios in 46 variants, five seeds, identical files in every mode.

## Benchmark methodology

The clean version of each batch is kept as ground truth, and the pipeline never sees it. Output is compared with it row by row. Seeds used during development are excluded from evaluation. Expected outcomes were written down before the evaluation run. Details: [docs/experimental_methodology.md](docs/experimental_methodology.md).

## Experimental results

| Faulty batches (690,122 original rows) | No checks | Detection only | Self-healing |
|---|---|---|---|
| Correct rows loaded | 56.6% | 14.5% | 61.6% |
| Wrong rows loaded | 167,041 | 16,920 | 14,735 |
| Batches with wrong rows | 135 | 24 | 19 |
| Batches with partial output | 20 | 0 | 0 |

- **Cost:** checks take time. A clean 5,000-row batch needs 336 ms, against 64 ms for the plain job.
- **Scale:** 100,000 clean records take 7.8 s in 5,000-row files (about 12,900 records per second) with a peak of 84 MB of memory.
- **All wrong rows in the self-healing run came from undetected batches.** Recovered batches contained none.

Full results: [docs/results.md](docs/results.md). Raw data: [results/raw](results/raw).

## Limitations

The data is synthetic and the faults are self-written. Small shifts pass unnoticed, plausible wrong values cannot be found, and SQLite allows one writer. The full list is in [docs/limitations.md](docs/limitations.md).

## Future improvements

- Evaluate on public datasets with documented errors, and with faults written by someone else.
- Add a seasonal model for volume.
- Calibrate the evidence score against labelled incidents.
- Allow quarantined rows to be corrected and resubmitted.
- Watch a folder or run on a schedule.

## Usage

| Command | Purpose |
|---|---|
| `.\selfheal.cmd generate` | Write clean sample files to `runtime\samples` |
| `.\selfheal.cmd run <file or folder>` | Process CSV, JSON or JSON Lines files |
| `.\selfheal.cmd simulate` | List fault scenarios; add a name to run one |
| `.\selfheal.cmd incidents [id]` | List incidents, or show one with its evidence |
| `.\selfheal.cmd quarantine <batch id>` | Show rows set aside |
| `.\selfheal.cmd release <batch id>` | Load a held batch after checking it |
| `.\selfheal.cmd benchmark` | Repeat all experiments (about 16 minutes on the test laptop) |

To use other data, edit [config/contract.yaml](config/contract.yaml) and choose a new `--workspace`.

## Dashboard

```powershell
.\selfheal.cmd dashboard
```

It opens at http://localhost:8502 with seven pages: overview, monitoring, data quality, incidents, recovery analytics, experiment results and failure simulation. Run the demo first so there is data to see. A presentation script is in [docs/demo_guide.md](docs/demo_guide.md).

| Overview | Failure simulation |
|---|---|
| ![Dashboard overview](docs/media/overview.jpg) | ![Failure simulation](docs/media/simulation.jpg) |
| **Incidents** | **Data quality** |
| ![Incident list with diagnosis](docs/media/incidents.jpg) | ![Data quality trends](docs/media/quality.jpg) |
| **Recovery analytics** | **Experiment results** |
| ![Recovery analytics](docs/media/recovery.jpg) | ![Experiment results](docs/media/experiments.jpg) |

## Project structure

```text
config/            Data contract, root causes, recovery policies, scenarios, experiments
src/selfheal/      Pipeline, detectors, diagnosis, verification, command line
  recovery/        Recovery strategies and the engine that selects them
  benchmark/       Experiments, scoring against ground truth, charts
  dashboard/       Streamlit pages
tests/             Automated tests
results/           Raw measurements, summary tables, charts, configuration used
docs/              Design, methodology, results and limitations
```

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest
```

232 tests cover every component, unsuccessful recoveries, crash recovery, deliberate damage to staged data, all dashboard pages, and a check that the published summary follows from the raw results.

GitHub Actions runs the suite and the end-to-end demo on Windows for every push.

## Documentation

| Document | Contents |
|---|---|
| [Architecture](docs/architecture.md) | Components, data model and design decisions |
| [Experimental methodology](docs/experimental_methodology.md) | Ground truth, seeds, metrics and controls |
| [Results](docs/results.md) | All measurements, including the failures |
| [Recovery strategies](docs/recovery_strategies.md) | What is repaired, what is held, and why |
| [Limitations](docs/limitations.md) | What the project does not show |
| [Demo guide](docs/demo_guide.md) | Presentation script |
| [Changelog](CHANGELOG.md) | Release history |
| [Contributing](CONTRIBUTING.md) | Setup and ground rules for changes |

## License

Released under the [MIT License](LICENSE).

## Related work

- **Data validation systems.** Deequ [1] provides declarative constraints and anomaly detection on data metrics at scale. TensorFlow Data Validation [2] infers a schema and checks incoming data against it. Great Expectations and dbt tests are widely used open-source tools of this kind. They mainly detect and report; this project uses similar checks as input for diagnosis and recovery.
- **Data repair.** HoloClean [3] infers probable values for erroneous cells. This project takes the opposite position: it converts only when there is one lossless reading, and otherwise quarantines.
- **Error detection and diagnosis.** Abedjan et al. [4] compare error detection tools on real datasets and find that no single one dominates. Data X-Ray [5] explains errors by finding properties they share. The classifier here is much simpler and uses a hand-written knowledge base.
- **Pipeline reliability.** Orchestrators such as Apache Airflow retry failed tasks but do not judge the data. Delta Lake [6] provides ACID transactions on object stores; staging and atomic publishing apply the same idea on a small scale. Foidl et al. [7] study causes of data-related issues in pipelines.
- **Self-healing systems.** The loop of monitoring, analysing, planning and acting follows autonomic computing [8].

None of these ideas is new. The project contributes a small, complete implementation that combines them, and an evaluation against ground truth that includes its failures.

1. Schelter et al. (2018). Automating large-scale data quality verification. *PVLDB*. [doi:10.14778/3229863.3229867](https://doi.org/10.14778/3229863.3229867)
2. Breck et al. (2019). Data validation for machine learning. *MLSys*.
3. Rekatsinas et al. (2017). HoloClean: holistic data repairs with probabilistic inference. *PVLDB*. [doi:10.14778/3137628.3137631](https://doi.org/10.14778/3137628.3137631)
4. Abedjan et al. (2016). Detecting data errors: where are we and what needs to be done? *PVLDB*. [doi:10.14778/2994509.2994518](https://doi.org/10.14778/2994509.2994518)
5. Wang, Dong, Meliou (2015). Data X-Ray: a diagnostic tool for data errors. *SIGMOD*. [doi:10.1145/2723372.2750549](https://doi.org/10.1145/2723372.2750549)
6. Armbrust et al. (2020). Delta Lake: high-performance ACID table storage over cloud object stores. *PVLDB*. [doi:10.14778/3415478.3415560](https://doi.org/10.14778/3415478.3415560)
7. Foidl et al. (2024). Data pipeline quality: influencing factors, root causes of data-related issues, and processing problem areas for developers. *Journal of Systems and Software*. [doi:10.1016/j.jss.2023.111855](https://doi.org/10.1016/j.jss.2023.111855)
8. Kephart, Chess (2003). The vision of autonomic computing. *Computer*. [doi:10.1109/MC.2003.1160055](https://doi.org/10.1109/MC.2003.1160055)
