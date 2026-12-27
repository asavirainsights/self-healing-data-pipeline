import pytest

from conftest import by_code
from selfheal.anomaly import build_profile, detect_anomalies, z_score
from selfheal.generation import generate_clean_batch
from selfheal.schema_drift import compare_schema, infer_type


def schema(context, config, frame):
    findings, differences = compare_schema(context(frame), config.settings["schema"])
    return by_code(findings), {(d.kind, d.column): d for d in differences}


def test_no_drift_on_clean_or_reordered_columns(clean, context, config):
    assert schema(context, config, clean) == ({}, {})
    assert schema(context, config, clean[clean.columns[::-1]]) == ({}, {})


def test_added_column_is_harmless(clean, context, config):
    found, diffs = schema(context, config, clean.assign(currency="USD"))
    assert set(found) == {"schema.column_added"}
    assert not diffs[("added", "currency")].breaking and diffs[("added", "currency")].severity == "LOW"


def test_removed_columns_are_graded_by_importance(clean, context, config):
    _, diffs = schema(context, config, clean.drop(columns=["amount", "customer_segment"]))
    assert diffs[("removed", "amount")].severity == "CRITICAL" and diffs[("removed", "amount")].breaking
    assert diffs[("removed", "customer_segment")].severity == "MEDIUM"


@pytest.mark.parametrize("name, known", [("cust_id", True), ("customer_ref", False)])
def test_rename_is_recognised_from_name_and_values(clean, context, config, name, known):
    found, diffs = schema(context, config, clean.rename(columns={"customer_id": name}))
    assert found["schema.rename_candidate"].details["known_alias"] is known
    assert set(diffs) == {("renamed", "customer_id")}


def test_unrelated_new_column_is_not_a_rename(clean, context, config):
    found, _ = schema(context, config, clean.drop(columns="customer_id").assign(note="hello"))
    assert "schema.rename_candidate" not in found and "schema.missing_required" in found


def test_type_change_needs_most_values_to_fail(clean, context, config):
    clean.loc[:9, "amount"] = "bad"
    assert "schema.type_changed" not in schema(context, config, clean)[0]
    found, diffs = schema(context, config, clean.assign(amount="bad"))
    assert "schema.type_changed" in found and diffs[("type_changed", "amount")].breaking


def test_type_inference(clean):
    assert [infer_type(clean[c]) for c in ("quantity", "amount", "transaction_date", "store_region")] == \
        ["integer", "float", "date", "string"]


@pytest.fixture
def history(context):
    return [build_profile(context(generate_clean_batch(5, b, 2000)), len(generate_clean_batch(5, b, 2000)), 0) for b in range(8)]


def anomalies(context, config, history, frame, received=None, copies=0):
    ctx = context(frame)
    profile = build_profile(ctx, received or len(frame), copies)
    return by_code(detect_anomalies(ctx, profile, history, config.settings["anomaly"], copies))


def test_z_score_uses_the_floor_for_constant_history():
    assert z_score(110, [100, 100, 100], 5) == (2.0, 100.0, 5)


def test_normal_batch_is_quiet(context, config, history):
    assert anomalies(context, config, history, generate_clean_batch(5, 20, 2000)) == {}


def test_cold_start_skips_statistics(context, config, history):
    assert anomalies(context, config, history[:4], generate_clean_batch(5, 20, 200)) == {}


@pytest.mark.parametrize("received, copies, code", [
    (800, 0, "anomaly.volume_low"), (4000, 0, "anomaly.volume_high"), (3000, 1000, "anomaly.volume_from_duplicates")])
def test_volume_changes(context, config, history, received, copies, code):
    assert code in anomalies(context, config, history, generate_clean_batch(5, 20, 2000, jitter=False), received, copies)


def test_missing_rate_scale_and_mix_changes(context, config, history):
    frame = generate_clean_batch(5, 20, 2000, jitter=False)
    frame.loc[:400, "customer_segment"] = None
    frame["amount"] = [f"{float(a) * 1.5:.2f}" for a in frame["amount"]]
    frame.loc[:900, "store_region"] = "north"
    found = anomalies(context, config, history, frame)
    assert {"anomaly.missing_optional_rate", "anomaly.numeric_shift", "anomaly.category_shift"} <= set(found)
    assert found["anomaly.numeric_shift"].column == "amount"


def test_iqr_fences_find_valid_but_unusual_values(context, config, history):
    frame = generate_clean_batch(5, 20, 2000, jitter=False)
    frame.loc[:99, "amount"] = "8000.00"
    assert "anomaly.outlier_share" in anomalies(context, config, history, frame)
