"""Guided command-line demonstration. Everything printed comes from a real run."""

from __future__ import annotations

from pathlib import Path

from .injection import load_scenarios
from .pipeline import Pipeline
from .simulation import SimulationOutcome, next_batch_number, run_simulation, warm_up

SEED = 7
SIZE = 3000
SCENES = [
    ("S19/duplicates_and_bad_dates", "Two faults in one file: repeated records and impossible dates"),
    ("S13/known_alias", "A producer renames customer_id to cust_id"),
    ("S12/fails_once", "The load job dies half-way through writing"),
    ("S01/amount", "The amount column disappears: recovery would not be safe"),
]


def heading(text: str) -> None:
    print(f"\n{'=' * 78}\n{text}\n{'=' * 78}")


def show(pipe: Pipeline, outcome: SimulationOutcome) -> None:
    """Print detection, diagnosis, recovery and verification of one batch."""
    result, variant = outcome.result, outcome.injected.variant
    print(f"INJECTED    {variant.title}: {outcome.injected.affected} records affected")
    print(f"INGESTED    batch {result.batch_id}, {result.received} records, raw file preserved")
    print(f"DETECTED    {len(result.findings)} symptoms in {result.detection_ms:.0f} ms")
    for finding in result.findings:
        print(f"              - {finding.message}")
    for incident in result.incidents:
        print(f"DIAGNOSED   {incident.root_cause}  (severity {incident.severity}, evidence score {incident.confidence})")
        print(f"RECOVERY    {incident.strategy}: {incident.note}")
    for row in pipe.db.rows("SELECT attempt, outcome, detail FROM recovery_attempts WHERE batch_id=? AND strategy='rollback_and_retry'",
                            (result.batch_id,)):
        print(f"              attempt {row['attempt']}: {row['outcome']}. {row['detail']}")
    if result.checks:
        passed = sum(c.passed for c in result.checks)
        print(f"VERIFIED    {passed} of {len(result.checks)} independent checks passed")
        print(f"              {result.received} received = {result.loaded} loaded + {result.quarantined} quarantined"
              f" + {result.duplicates_removed} duplicates removed")
    else:
        print("VERIFIED    not applicable, nothing was loaded")
    time = f" in {result.recovery_ms:.0f} ms" if result.recovery_ms is not None else ""
    print(f"OUTCOME     {result.status}{time}")


def run_demo(workspace: Path, pause: bool = False) -> int:
    """Run the demonstration. Returns 1 if any scene ends differently than expected."""

    def wait() -> None:
        if pause:
            input("\nPress Enter to continue ")

    scenarios, as_expected = load_scenarios(), True
    with Pipeline(workspace) as pipe:
        heading("1. Clean data")
        have = len(pipe.db.baseline_profiles(20))
        count = max(3, pipe.config.settings["anomaly"]["min_history"] + 1 - have)
        for result in warm_up(pipe, SEED, SIZE, count):
            as_expected &= result.status == "COMPLETED"
            print(f"{result.batch_id}  {result.status}  {result.loaded} of {result.received} records loaded in {result.total_ms:.0f} ms")
        wait()
        for number, (key, title) in enumerate(SCENES, start=2):
            heading(f"{number}. {title}")
            outcome = run_simulation(pipe, scenarios[key], SEED, next_batch_number(pipe), SIZE)
            show(pipe, outcome)
            as_expected &= outcome.detection_match and outcome.recovery_match
            wait()
        heading("6. Audit trail")
        for table in ("batches", "incidents", "recovery_attempts", "quarantine_records", "record_changes", "verification_checks"):
            print(f"{table:<22}{pipe.db.scalar(f'SELECT COUNT(*) FROM {table}'):>8} rows")
    print(f"\nEvery scene ended as expected: {'yes' if as_expected else 'NO'}")
    print("Open the dashboard to see these batches:  .\\selfheal.cmd dashboard")
    return 0 if as_expected else 1
