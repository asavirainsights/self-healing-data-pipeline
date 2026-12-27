# Architecture

## Components

```mermaid
flowchart TB
    IN[CSV or JSON file] --> ING

    subgraph P[Pipeline]
        direction TB
        ING[Ingestion<br/>copy raw bytes, parse line by line] --> DET
        subgraph DET[Detection]
            direction LR
            SCH[Schema drift]
            VAL[Validation rules]
            ANO[Anomaly checks]
        end
        DET -->|symptoms| RCA[Root-cause classifier]
        RCA -->|incidents| ENG[Recovery engine]
        ENG -->|unsafe| HOLD[Hold or reject<br/>nothing is loaded]
        ENG -->|safe| COPY[Repair a working copy]
        COPY -->|repair may expose more problems| DET
        COPY --> STAGE[Load to staging in chunks]
        STAGE -->|fault| ROLL[Roll back, wait, retry]
        ROLL --> STAGE
        STAGE --> VER[Verification<br/>SQL checks and raw file recount]
        VER -->|any check fails| UNDO[Undo everything]
        VER -->|all pass| PUB[Publish in one transaction]
    end

    RAW[(Raw files)]
    DB[(SQLite<br/>output, incidents, audit)]
    ING --> RAW
    PUB --> DB
    HOLD --> DB
    UNDO --> DB
    DB --> DASH[Dashboard]
    DB --> CLI[Command line]
    OP[Operator] -->|release a held batch| ING
```

## Modules

| Module (`src/selfheal/`) | Responsibility |
|---|---|
| `config.py` | Loads and cross-checks the YAML files |
| `ingestion.py` | Preserves raw bytes, assigns batch ids, parses defensively |
| `coercion.py` | Strict typing, and the lossless conversions used in recovery |
| `validation.py` | Rule registry, rules derived from the contract, duplicate analysis |
| `schema_drift.py` | Added, removed, renamed and retyped columns, with severity |
| `anomaly.py` | Batch profiles, z-scores, IQR fences, category distance |
| `detection.py` | Runs all detectors and collects their symptoms |
| `root_cause.py` | Turns symptoms into incidents |
| `recovery/engine.py` | Chooses a strategy and enforces safety limits |
| `recovery/strategies.py` | The repairs, with an audit trail |
| `loader.py` | Staged loading, atomic publishing, rollback, error classification |
| `verification.py` | Independent checks before anything is published |
| `pipeline.py` | Orchestration |
| `database.py` | SQLite schema and queries |
| `generation.py`, `injection.py`, `simulation.py` | Synthetic data, controlled faults, expected against actual |
| `unguarded.py` | The comparison job without checks |
| `benchmark/` | Experiments, ground-truth scoring, metrics, report |
| `dashboard/`, `cli.py`, `demo.py` | User interfaces |

## Design decisions

**One file is one batch.** The file is the unit of lineage, quarantine and rollback. Splitting a large file into several batches would hide volume spikes, so large files are instead written in chunks.

**The batch id is a hash of the content.** Delivering the same file twice, even under another name, is recognised and skipped. This makes processing idempotent without coordination.

**Symptoms and causes are separate things.** Detectors report symptoms. The classifier decides which cause explains which symptoms. A renamed column produces a missing column, an unexpected column and thousands of nulls, but it is one incident.

**Repairs run on a working copy, all or nothing.** If one incident in a batch cannot be handled safely, none of the repairs are applied.

**Repair and inspection form a loop.** Some repairs expose problems that could not be seen before: missing values inside a renamed column, or a changed price level behind currency formatting. After such a repair the batch is inspected again, up to `max_passes` times. If it still does not settle, it is held.

**Verification does not reuse detection code.** It is written in SQL against what was really stored, and it recounts the raw file with a different method. It still shares the contract, so a wrong contract would mislead both.

**SQLite.** One file, no server, real transactions. Staging, publishing and the audit trail share a database, so publishing is atomic. The trade-off is a single writer.

**Rules, not a learned model.** Every diagnosis can be traced to named signals and weights in `config/root_causes.yaml`. There is no labelled incident history to train on, and training on self-injected faults would mostly teach a model the injector.

## Batch states

| State | Meaning | Rows in the output |
|---|---|---|
| `COMPLETED` | Loaded, no incident | All |
| `RECOVERED` | Loaded after recovery, all checks passed | All valid rows |
| `HELD` | Not safe to repair automatically | None |
| `REJECTED` | File cannot be read | None |
| `FAILED` | Retries used up, defect, or verification failed | None |
| `INTERRUPTED` | Process died; rolled back at the next start | None |
| `BLOCKED` | Problem found in detect-only mode | None |

## Storage

Each workspace folder holds `raw/<batch id>/<file>`, `pipeline.db` and `pipeline.log` (JSON lines). Main tables:

| Table | Content |
|---|---|
| `records_processed`, `records_staging` | Output, and output waiting for verification |
| `ingestion_history`, `batches` | Every delivery, and the state of each batch |
| `quality_findings`, `schema_observations`, `batch_metrics` | Symptoms, observed schemas, statistical profiles |
| `incidents`, `recovery_attempts` | Diagnosis with evidence, and each recovery attempt |
| `quarantine_records` | Rows set aside, with the original record |
| `transformations`, `record_changes` | What was repaired, down to old and new cell values |
| `verification_checks` | Expected and actual value of every check |
| `failure_injections` | Injected fault, expected and actual behaviour |
