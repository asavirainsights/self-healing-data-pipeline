import pandas as pd
import pytest

from selfheal.database import Database
from selfheal.generation import generate_clean_batch
from selfheal.injection import FaultPlan, build_batch, load_scenarios
from selfheal.models import BatchStatus
from selfheal.pipeline import DETECT_ONLY, Pipeline
from selfheal.simulation import next_batch_number, run_simulation, warm_up
from selfheal.unguarded import load_unguarded

SCENARIOS = load_scenarios()
# Variants placed near the detection limits; whether they are caught depends on the draw.
BORDERLINE = {"S05/optional_2pct", "S08/minus_10pct", "S09/plus_10pct", "S14/plus_5pct", "S15/region_8pct"}


def test_clean_batch_end_to_end(pipeline, clean, deliver):
    result = pipeline.process_file(deliver(clean))
    assert result.status == "COMPLETED" and not result.incidents and all(c.passed for c in result.checks)
    stored = pipeline.db.frame("SELECT * FROM records_processed ORDER BY source_row")
    assert stored["transaction_id"].tolist() == clean["transaction_id"].tolist()
    assert stored["amount"].tolist() == [float(a) for a in clean["amount"]]


def test_same_file_twice_is_loaded_once(pipeline, clean, deliver):
    first = pipeline.process_file(deliver(clean, "a.csv"))
    second = pipeline.process_file(deliver(clean, "renamed.csv"))
    assert not first.skipped and second.skipped
    assert pipeline.db.scalar("SELECT COUNT(*) FROM records_processed") == 200
    outcomes = [r["outcome"] for r in pipeline.db.rows("SELECT outcome FROM ingestion_history ORDER BY id")]
    assert outcomes == ["ACCEPTED", "SKIPPED_ALREADY_HANDLED"]


def test_overlapping_delivery_loads_only_new_rows(pipeline, clean, deliver):
    pipeline.process_file(deliver(clean.iloc[:120], "a.csv"))
    result = pipeline.process_file(deliver(clean.iloc[80:], "b.csv"))
    assert result.causes == {"duplicate_records"} and (result.loaded, result.duplicates_removed) == (80, 40)
    assert pipeline.db.scalar("SELECT COUNT(DISTINCT transaction_id) FROM records_processed") == 200


def test_changed_values_for_a_loaded_key_are_a_conflict(pipeline, clean, deliver):
    pipeline.process_file(deliver(clean, "a.csv"))
    later = pd.concat([generate_clean_batch(5, 2, 200, jitter=False), clean.iloc[[0]].assign(amount="1.23")])
    result = pipeline.process_file(deliver(later, "b.csv"))
    assert result.causes == {"conflicting_duplicates"} and result.quarantined == 1


def test_json_input_behaves_like_csv(pipeline, clean, deliver):
    clean.loc[0, "quantity"] = "0"
    result = pipeline.process_file(deliver(clean, "a.jsonl"))
    assert (result.status, result.loaded, result.quarantined) == ("RECOVERED", 199, 1)


def test_empty_batch_and_directory_with_a_foreign_file(pipeline, clean, deliver, tmp_path):
    deliver(clean, "a.csv"), deliver("x", "b.txt"), deliver("", "c.csv")
    results = pipeline.process_directory(tmp_path / "in")
    assert [r.status for r in results] == ["COMPLETED", "REJECTED", "REJECTED"]


def test_header_only_file_loads_zero_rows(pipeline, clean, deliver):
    result = pipeline.process_file(deliver(clean.iloc[:0]))
    assert result.received == result.loaded == 0 and result.status in ("COMPLETED", "HELD")


def test_detect_only_mode_reports_but_does_not_repair(tmp_path, config, clean, deliver):
    with Pipeline(tmp_path / "d", config, DETECT_ONLY) as p:
        blocked = p.process_file(deliver(pd.concat([clean, clean.head(5)]), "a.csv"))
        failed = p.process_file(deliver(clean, "b.csv"), FaultPlan(publish_failures=1))
        assert (blocked.status, failed.status) == ("BLOCKED", "FAILED")
        assert p.db.scalar("SELECT COUNT(*) FROM records_processed") == 0
        assert p.db.scalar("SELECT COUNT(*) FROM records_staging") == 0


def test_crash_mid_run_is_rolled_back_on_restart(tmp_path, config, clean, deliver, monkeypatch):
    path = deliver(clean)
    p = Pipeline(tmp_path / "ws", config)

    class Kill(FaultPlan):
        def before_publish(self, attempt):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        p.process_file(path, Kill())
    assert p.db.scalar("SELECT COUNT(*) FROM records_staging") == 200
    p.close()
    with Pipeline(tmp_path / "ws", config) as restarted:
        assert restarted.db.scalar("SELECT status FROM batches") == BatchStatus.INTERRUPTED
        assert restarted.db.scalar("SELECT COUNT(*) FROM records_staging") == 0
        assert restarted.process_file(path).status == "COMPLETED"


def test_history_survives_restart(tmp_path, config, clean, deliver):
    with Pipeline(tmp_path / "ws", config) as p:
        incident = p.process_file(deliver(pd.concat([clean, clean.head(4)]))).incidents[0]
    db = Database(tmp_path / "ws" / "pipeline.db", config.contract)
    row = db.rows("SELECT * FROM incidents")[0]
    checks = db.scalar("SELECT COUNT(*) FROM verification_checks WHERE passed=1")
    db.close()
    assert row["incident_id"] == incident.incident_id and row["root_cause"] == "duplicate_records"
    assert (row["status"], row["strategy"], row["verification"]) == ("RECOVERED", "deduplicate", "PASSED")
    assert row["recovery_ms"] > 0 and row["resolved_at"] and "quality.duplicate_exact" in row["evidence"]
    assert checks == 11


def test_held_batch_can_be_released_by_an_operator(pipeline):
    warm_up(pipeline, 5, 600)
    held = run_simulation(pipeline, SCENARIOS["S08/minus_70pct"], 5, 50, 600).result
    assert held.status == "HELD"
    released = pipeline.release(held.batch_id)
    assert released.status == "COMPLETED" and released.loaded == held.received
    assert pipeline.db.scalar("SELECT status FROM incidents WHERE batch_id=?", (held.batch_id,)) == "RESOLVED_MANUALLY"


def test_unusable_batch_cannot_be_released(pipeline, clean, deliver):
    held = pipeline.process_file(deliver(clean.drop(columns="amount")))
    with pytest.raises(ValueError, match="unusable"):
        pipeline.release(held.batch_id)
    with pytest.raises(ValueError, match="not a held batch"):
        pipeline.release("B-none")


def test_faulty_batches_do_not_enter_the_baseline(pipeline):
    warm_up(pipeline, 5, 600)
    run_simulation(pipeline, SCENARIOS["S04/exact_40pct"], 5, 50, 600)
    run_simulation(pipeline, SCENARIOS["S08/minus_70pct"], 5, 51, 600)
    assert len(pipeline.db.baseline_profiles(20)) == 8


# -- injection -------------------------------------------------------------

@pytest.mark.parametrize("key", SCENARIOS)
def test_injection_is_reproducible_and_changes_the_batch(key):
    one, two = (build_batch(SCENARIOS[key], 3, 4, 300) for _ in range(2))
    clean = build_batch(None, 3, 4, 300)
    assert one.text == two.text and one.affected == two.affected > 0
    changed = one.text != clean.text or one.hooks.chunk_failures or one.hooks.publish_failures
    assert changed and one.truth.equals(clean.truth)


def test_injection_is_recorded_with_expected_and_actual(pipeline):
    warm_up(pipeline, 5, 600)
    outcome = run_simulation(pipeline, SCENARIOS["S04/exact_10pct"], 5, 60, 600)
    row = pipeline.db.rows("SELECT * FROM failure_injections")[0]
    assert outcome.injected.affected == row["affected"] == outcome.result.duplicates_removed
    assert row["expected_causes"] == row["actual_causes"] and row["expected_status"] == row["actual_status"]


@pytest.fixture(scope="module")
def simulated(tmp_path_factory, config):
    fast = config.with_overrides(settings={"storage": {"chunk_size": 500}})
    with Pipeline(tmp_path_factory.mktemp("sim") / "ws", fast) as p:
        warm_up(p, 5, 1500)
        yield {k: run_simulation(p, v, 5, next_batch_number(p), 1500) for k, v in SCENARIOS.items() if k not in BORDERLINE}


@pytest.mark.parametrize("key", [k for k in SCENARIOS if k not in BORDERLINE])
def test_scenario_is_diagnosed_and_handled_as_expected(simulated, key):
    outcome = simulated[key]
    assert outcome.result.causes == set(SCENARIOS[key].expected_causes)
    assert outcome.result.status == SCENARIOS[key].expected_status
    if outcome.result.status in BatchStatus.LOADED:
        assert all(c.passed for c in outcome.result.checks)
        r = outcome.result
        assert r.loaded + r.quarantined + r.duplicates_removed == r.received
    else:
        assert outcome.result.loaded == 0


# -- comparison baseline ----------------------------------------------------

def test_unguarded_job_loads_bad_data_and_leaves_partial_output(tmp_path, config, clean, deliver):
    db = Database(tmp_path / "u.db", config.contract)
    dirty = load_unguarded(db, deliver(pd.concat([clean, clean.head(5)]), "a.csv"), 50)
    partial = load_unguarded(db, deliver(clean.iloc[:150], "b.csv"), 50, FaultPlan(chunk_failures=1))
    missing = load_unguarded(db, deliver(clean.drop(columns="amount"), "c.csv"), 50)
    db.close()
    assert (dirty.status, dirty.loaded) == ("COMPLETED", 205)
    assert (partial.status, partial.loaded) == ("FAILED", 50)
    assert (missing.status, missing.loaded) == ("FAILED", 0)
