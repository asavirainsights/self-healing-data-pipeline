# Experimental methodology

## Questions

1. How reliably does the system detect and diagnose injected faults, and how often does it raise false alarms on clean data?
2. What reaches the output table with no checks, with detection only, and with self-healing?
3. What does the protection cost in time and memory, and how does that scale?
4. Do the chosen recovery strategies give better data than the alternatives?

## Data

Synthetic retail transactions with eight columns, generated from a seed. Clean batches vary naturally: row count (about 3% standard deviation), price level, category mix, and about 2% missing values in the optional column. Without this variation a false-alarm rate would mean nothing.

## Fault injection

`config/scenarios.yaml` defines 19 scenarios in several variants. Each variant lists the expected root causes and the expected final state. Expectations were written before the evaluation runs. Some variants were chosen to lie near or below the detection thresholds, such as a 10% drop in volume, so misses are expected.

Injectors do not share code with detectors. They do share an author, which is a limitation (see [limitations](limitations.md)).

## Experiments

| | Setup | Purpose |
|---|---|---|
| A | Clean batches, unguarded job and full pipeline | Cost of protection |
| B | Faulty batches, `unguarded` and `detect_only` | Behaviour without recovery |
| C | The same files, `self_healing` | Detection, diagnosis, recovery |
| D | 5,000 to 100,000 records, each run in its own process | Scaling of time and memory |
| E | Alternative strategies and retry limits on identical inputs | Quality of recovery choices |

- **unguarded** is a plain `read_csv` and append job. It is a low bar, representing a script without checks.
- **detect_only** uses the same detectors but stops at the first problem. It is the fairer comparison for recovery.

In B and C, each run starts with clean warm-up batches. Faulty batches then arrive in random order, and each is followed by a clean control batch. The report refuses to compare modes unless the file hashes match.

In D there is no warm-up. One in five files is faulty (duplicates and impossible dates); with a single file, that file is faulty. In E, safety limits are lifted so that every strategy is applied to the whole fault. For the retry test, each load attempt fails with probability 0.5, using the same random draws for every retry limit.

## Ground truth

The clean version of every batch is kept, and the pipeline never sees it. After each run the output is compared with it row by row:

- **correct**: present once, all values equal
- **placeholder**: correct, except that an optional value carries the explicit placeholder
- **wrong**: altered value, surplus copy, or a row that never existed
- **missing**: not in the output

This measures data correctness independently of the pipeline's own verification.

## Metric definitions

| Metric | Definition |
|---|---|
| Detected | A faulty batch raised at least one incident |
| False positive | A clean batch raised at least one incident |
| Exact diagnosis | The set of diagnosed causes equals the injected set |
| Automatic recovery rate | Batches ending as `RECOVERED` / all faulty batches, including those that should not be repaired |
| Recoverable recovery rate | The same, among variants designed to be recoverable |
| Recovery success rate | Recovered incidents / incidents where recovery was attempted |
| Detection latency | Start of inspection to stored incidents |
| Recovery time | Detection (for load faults: first failure) to verified, published output, including backoff |
| MTTR | Mean recovery time over recovered batches |

Recall depends on which variants are included and how subtle they are. It describes this fault set and is not an estimate for real-world faults.

## Separating development and evaluation

Seed 999 was used while debugging and seed 5 in the tests. Running them exposed three design errors, which were fixed before the evaluation:

1. Missing values inside a renamed column went unnoticed until verification rejected the output.
2. A valid row was quarantined because its duplicate was invalid.
3. Unconverted category synonyms looked like a change in the category mix.

Evaluation uses seeds 101 to 105 (B, C, E) and other unused seeds for A, D and the retry test. Detection thresholds were set once and not tuned to the results.

## Reproducing

```powershell
.\selfheal.cmd benchmark
```

Add `--profile quick` for a short check, which writes to `runtime/quick_results`. Add `--report-only` to rebuild tables and charts from the stored raw rows. `results/config_used` holds the configuration of the published run and `results/run_info.json` the environment. Counts are reproducible exactly; timings vary with the machine.
