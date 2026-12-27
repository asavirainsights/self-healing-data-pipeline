import json

import pandas as pd
import pytest

from selfheal.injection import FaultPlan
from selfheal.models import CheckResult
from selfheal.pipeline import Pipeline


def loaded(pipeline):
    return pipeline.db.frame("SELECT * FROM records_processed ORDER BY source_row")


def test_duplicates_are_removed_once_and_kept_accessible(pipeline, clean, deliver):
    result = pipeline.process_file(deliver(pd.concat([clean, clean.head(10)])))
    assert (result.status, result.loaded, result.duplicates_removed) == ("RECOVERED", 200, 10)
    kept = pipeline.db.rows("SELECT disposition, payload FROM quarantine_records")
    assert len(kept) == 10 and {k["disposition"] for k in kept} == {"DUPLICATE_REMOVED"}
    assert json.loads(kept[0]["payload"])["transaction_id"] == clean["transaction_id"][0]


def test_invalid_rows_are_quarantined_and_the_rest_loads(pipeline, clean, deliver):
    clean.loc[[2, 9], "amount"] = "-3"
    result = pipeline.process_file(deliver(clean))
    assert (result.status, result.loaded, result.quarantined) == ("RECOVERED", 198, 2)
    assert [r["row_number"] for r in pipeline.db.rows("SELECT row_number FROM quarantine_records ORDER BY 1")] == [3, 10]
    assert set(loaded(pipeline)["source_row"]) == set(range(1, 201)) - {3, 10}


def test_too_many_invalid_rows_hold_the_batch(pipeline, clean, deliver):
    clean.loc[:59, "amount"] = "-3"
    result = pipeline.process_file(deliver(clean))
    assert result.status == "HELD" and result.loaded == 0 and loaded(pipeline).empty
    assert result.incidents[0].status == "CONTAINED" and "limit" in result.incidents[0].note


def test_combined_quarantine_limit_holds_the_batch(pipeline, clean, deliver):
    clean.loc[:37, "amount"] = "-3"             # 19%, under its own limit
    clean.loc[100:137, "customer_id"] = None    # 19%, under its own limit
    result = pipeline.process_file(deliver(clean))
    assert result.status == "HELD" and "38.0% of the batch" in " ".join(i.note for i in result.incidents)
    assert pipeline.db.scalar("SELECT COUNT(*) FROM quarantine_records") == 0


def test_every_converted_cell_is_recorded(pipeline, clean, deliver):
    original = clean["amount"].tolist()
    clean["amount"] = [f"USD {float(a):,.2f}" for a in clean["amount"]]
    result = pipeline.process_file(deliver(clean))
    assert result.status == "RECOVERED"
    assert loaded(pipeline)["amount"].tolist() == [float(a) for a in original]
    change = pipeline.db.rows("SELECT * FROM record_changes WHERE row_number=1")[0]
    assert (change["old_value"], change["new_value"]) == (clean["amount"][0], original[0])


def test_known_alias_is_mapped_and_unknown_name_is_held(pipeline, clean, deliver):
    ok = pipeline.process_file(deliver(clean.rename(columns={"customer_id": "cust_id"}), "a.csv"))
    no = pipeline.process_file(deliver(clean.rename(columns={"customer_id": "customer_ref"}), "b.csv"))
    assert (ok.status, no.status) == ("RECOVERED", "HELD")
    assert "not an approved alias" in no.incidents[0].note


def test_problems_hidden_by_a_rename_are_found_on_the_second_pass(pipeline, clean, deliver):
    clean.loc[:4, "customer_id"] = None
    result = pipeline.process_file(deliver(clean.rename(columns={"customer_id": "cust_id"})))
    assert result.causes == {"renamed_column", "missing_required_values"}
    assert (result.status, result.loaded, result.quarantined) == ("RECOVERED", 195, 5)


def test_scale_change_hidden_behind_formatting_is_held_on_the_second_pass(pipeline):
    from selfheal.generation import generate_clean_batch, serialise, write_text
    from selfheal.simulation import warm_up

    warm_up(pipeline, 5, 600)
    frame = generate_clean_batch(5, 40, 600)
    frame["amount"] = [f"USD {float(a) * 2:,.2f}" for a in frame["amount"]]
    result = pipeline.process_file(write_text(pipeline.workspace / "x.csv", serialise(frame)))
    assert result.causes == {"unexpected_data_type", "numeric_distribution_shift"}
    assert result.status == "HELD" and result.loaded == 0


def test_batch_is_held_when_repairs_do_not_settle(tmp_path, config, clean, deliver):
    clean.loc[:4, "customer_id"] = None
    once = config.with_overrides(settings={"recovery": {"max_passes": 1}})
    with Pipeline(tmp_path / "once", once) as p:
        result = p.process_file(deliver(clean.rename(columns={"customer_id": "cust_id"})))
    assert result.status == "HELD" and "not stable" in result.incidents[-1].note


def test_missing_required_column_is_never_repaired(pipeline, clean, deliver):
    result = pipeline.process_file(deliver(clean.drop(columns="amount")))
    assert result.status == "HELD" and result.incidents[0].strategy == "hold_batch"


def test_missing_optional_column_loads_as_null(pipeline, clean, deliver):
    result = pipeline.process_file(deliver(clean.drop(columns="customer_segment")))
    assert result.status == "RECOVERED" and loaded(pipeline)["customer_segment"].isna().all()


def test_corrupt_lines_keep_their_raw_text(pipeline, clean, deliver):
    text = clean.to_csv(index=False, lineterminator="\n").split("\n")
    text[5] = "garbage line"
    result = pipeline.process_file(deliver("\n".join(text)))
    assert (result.status, result.loaded) == ("RECOVERED", 199)
    assert json.loads(pipeline.db.scalar("SELECT payload FROM quarantine_records")) == {"raw_text": "garbage line"}


# -- retries and rollback -------------------------------------------------

@pytest.fixture
def chunked(tmp_path, config):
    with Pipeline(tmp_path / "ws", config.with_overrides(settings={"storage": {"chunk_size": 50}})) as p:
        yield p


@pytest.mark.parametrize("failures", [1, 3])
def test_transient_failure_is_retried_without_duplicate_output(chunked, clean, deliver, failures):
    result = chunked.process_file(deliver(clean), FaultPlan(chunk_failures=failures))
    assert result.status == "RECOVERED" and result.incidents[0].retry_count == failures
    assert len(loaded(chunked)) == 200 and loaded(chunked)["transaction_id"].is_unique
    outcomes = [r["outcome"] for r in chunked.db.rows("SELECT outcome FROM recovery_attempts ORDER BY id")]
    assert outcomes == ["ROLLED_BACK_WILL_RETRY"] * failures + ["SUCCEEDED"]


def test_partial_output_really_existed_and_was_rolled_back(chunked, clean, deliver):
    chunked.process_file(deliver(clean), FaultPlan(chunk_failures=1))
    assert "50 partial rows removed" in chunked.db.scalar("SELECT detail FROM recovery_attempts ORDER BY id")


def test_retries_are_limited_and_leave_nothing_behind(chunked, clean, deliver):
    path = deliver(pd.concat([clean, clean.head(3)]))
    result = chunked.process_file(path, FaultPlan(chunk_failures=99))
    assert result.status == "FAILED" and {i.status for i in result.incidents} == {"FAILED"}
    assert chunked.db.scalar("SELECT COUNT(*) FROM recovery_attempts WHERE strategy='rollback_and_retry'") == 4
    for table in ("records_staging", "records_processed", "quarantine_records"):
        assert chunked.db.scalar(f"SELECT COUNT(*) FROM {table}") == 0
    assert chunked.process_file(path).status == "RECOVERED", "a failed batch can be submitted again"


def test_storage_failure_at_publish_is_retried(pipeline, clean, deliver):
    result = pipeline.process_file(deliver(clean), FaultPlan(publish_failures=1))
    assert result.status == "RECOVERED" and result.causes == {"storage_failure"} and result.loaded == 200


def test_defects_are_not_retried(pipeline, clean, deliver):
    class Broken(FaultPlan):
        def before_chunk(self, attempt, chunk):
            raise ZeroDivisionError("bug")

    result = pipeline.process_file(deliver(clean), Broken())
    assert result.status == "FAILED" and result.causes == {"processing_defect"}
    assert result.incidents[0].retry_count == 0


# -- verification -----------------------------------------------------------

def test_verification_failure_blocks_the_output(pipeline, clean, deliver, monkeypatch):
    clean.loc[0, "amount"] = "-3"
    monkeypatch.setattr(pipeline.verifier, "verify", lambda *a: [CheckResult("forced", False, 0, 1)])
    result = pipeline.process_file(deliver(clean))
    assert result.status == "FAILED" and result.loaded == 0 and loaded(pipeline).empty
    assert result.incidents[0].status == "FAILED" and result.incidents[0].verification == "FAILED"


@pytest.mark.parametrize("damage, check", [
    ("UPDATE records_staging SET amount=NULL WHERE source_row=1", "missing_required_values"),
    ("UPDATE records_staging SET amount=-1 WHERE source_row=1", "values_outside_contract"),
    ("UPDATE records_staging SET payment_method='x' WHERE source_row=1", "values_outside_contract"),
    ("UPDATE records_staging SET transaction_date='2026-02-30' WHERE source_row=1", "invalid_types_or_dates"),
    ("UPDATE records_staging SET quantity='many' WHERE source_row=1", "invalid_types_or_dates"),
    ("DELETE FROM records_staging WHERE source_row=1", "reconciliation_input_equals_loaded_plus_set_aside"),
    ("UPDATE records_staging SET transaction_id=(SELECT transaction_id FROM records_staging WHERE source_row=2) "
     "WHERE source_row=1", "duplicate_keys"),
    ("UPDATE records_staging SET source_row=2 WHERE source_row=1", "source_rows_accounted_once"),
])
def test_verifier_catches_silent_damage_to_staged_rows(pipeline, clean, deliver, monkeypatch, damage, check):
    stage = pipeline.loader.stage

    def damaged(*args):
        count = stage(*args)
        pipeline.db.conn.execute(damage)
        pipeline.db.conn.commit()
        return count

    monkeypatch.setattr(pipeline.loader, "stage", damaged)
    result = pipeline.process_file(deliver(clean))
    assert result.status == "FAILED" and loaded(pipeline).empty
    assert check in [c.name for c in result.checks if not c.passed]


def test_verifier_catches_a_changed_raw_file(pipeline, clean, deliver, monkeypatch):
    stage = pipeline.loader.stage

    def tamper(batch_id, *args):
        path = pipeline.db.batch(batch_id)["raw_path"]
        with open(path, "ab") as handle:
            handle.write(b"extra\n")
        return stage(batch_id, *args)

    monkeypatch.setattr(pipeline.loader, "stage", tamper)
    result = pipeline.process_file(deliver(clean))
    assert result.status == "FAILED" and "raw_file_unchanged" in result.error


# -- policy ---------------------------------------------------------------

def test_policy_can_be_changed_by_configuration(tmp_path, config, clean, deliver):
    strict = config.with_overrides(policies={"duplicate_records": {"strategy": "hold_batch"}})
    with Pipeline(tmp_path / "strict", strict) as p:
        assert p.process_file(deliver(pd.concat([clean, clean.head(5)]))).status == "HELD"
    assert config.policies["duplicate_records"]["strategy"] == "deduplicate"


def test_low_evidence_prevents_automatic_repair(tmp_path, config, clean, deliver):
    careful = config.with_overrides(policies={"duplicate_records": {"min_confidence": 0.9}})
    with Pipeline(tmp_path / "careful", careful) as p:
        result = p.process_file(deliver(pd.concat([clean, clean.head(5)])))
    assert result.status == "HELD" and "evidence score" in result.incidents[0].note


def test_unknown_strategy_is_rejected_at_start(tmp_path, config):
    with pytest.raises(ValueError, match="unknown strategy"):
        Pipeline(tmp_path / "x", config.with_overrides(policies={"volume_drop": {"strategy": "magic"}}))
