import pandas as pd
import pytest

from conftest import by_code, rows_of
from selfheal.coercion import normalise_value
from selfheal.config import ConfigError, Contract, load_config, read_yaml, CONFIG_DIR
from selfheal.validation import find_duplicates, rules_from_contract, validate_rows


def findings(context, config, frame):
    return validate_rows(context(frame), rules_from_contract(config.contract))


def test_clean_data_has_no_findings(clean, context, config):
    assert findings(context, config, clean) == []


@pytest.mark.parametrize("column, value, code", [
    ("customer_id", None, "quality.null_required"),
    ("customer_id", "X1", "quality.type_invalid"),
    ("amount", "abc", "quality.type_invalid"),
    ("amount", "inf", "quality.type_invalid"),
    ("amount", "-1", "quality.range"),
    ("amount", "10000.01", "quality.range"),
    ("quantity", "2.5", "quality.type_invalid"),
    ("quantity", "0", "quality.range"),
    ("transaction_date", "2026-02-30", "quality.date_invalid"),
    ("transaction_date", "01/02/2026", "quality.date_invalid"),
    ("transaction_date", "1999-01-01", "quality.range"),
    ("payment_method", "crypto", "quality.category"),
    ("customer_segment", "alien", "quality.category"),
])
def test_each_violation_is_located_exactly(clean, context, config, column, value, code):
    clean.loc[[3, 7], column] = value
    found = findings(context, config, clean)
    assert [f.code for f in found] == [code]
    assert found[0].column == column and rows_of(found[0]) == [3, 7]
    assert found[0].ratio == pytest.approx(0.01)


@pytest.mark.parametrize("column, value", [("amount", "0.01"), ("amount", "10000"), ("quantity", "1"),
                                           ("quantity", "100"), ("customer_segment", None)])
def test_boundary_values_and_optional_nulls_are_valid(clean, context, config, column, value):
    clean.loc[0, column] = value
    assert findings(context, config, clean) == []


def test_cross_field_rule(clean, context, config):
    clean.loc[4, ["amount", "quantity"]] = ["9000", "60"]
    assert rows_of(by_code(findings(context, config, clean))["quality.range"]) == [4]


def test_rules_follow_the_contract():
    raw = read_yaml(CONFIG_DIR / "contract.yaml")
    raw["columns"]["discount"] = {"type": "float", "required": True, "min": 0}
    rules = [r.rule for r in rules_from_contract(Contract.from_dict(raw)) if r.columns == ("discount",)]
    assert rules == ["not_null", "type", "range"]


def test_contract_refuses_imputing_required_columns():
    raw = read_yaml(CONFIG_DIR / "contract.yaml")
    raw["columns"]["customer_id"]["impute"] = "C000000"
    with pytest.raises(ConfigError, match="never be imputed"):
        Contract.from_dict(raw)


def test_exact_copies_are_separated_from_conflicts(clean, context):
    conflict = clean.iloc[[5]].assign(amount="999.00")
    frame = pd.concat([clean, clean.iloc[[1, 1]], conflict], ignore_index=True)
    found = by_code(find_duplicates(context(frame)))
    assert rows_of(found["quality.duplicate_exact"]) == [200, 201]
    assert rows_of(found["quality.duplicate_conflict"]) == [5, 202]


def test_formatting_differences_are_not_conflicts(clean, context):
    clean.loc[0, "amount"] = "12.50"
    frame = pd.concat([clean, clean.iloc[[0]].assign(amount="12.5")], ignore_index=True)
    assert set(by_code(find_duplicates(context(frame)))) == {"quality.duplicate_exact"}


def test_an_invalid_version_does_not_compete_with_a_valid_one(clean, context):
    frame = pd.concat([clean, clean.iloc[[0]].assign(amount="-5")], ignore_index=True)
    assert find_duplicates(context(frame), invalid_rows=pd.Index([200]).to_numpy()) == []


def test_null_keys_are_not_duplicates_of_each_other(clean, context):
    clean.loc[[0, 1], "transaction_id"] = None
    assert find_duplicates(context(clean)) == []


@pytest.mark.parametrize("column, raw, expected", [
    ("amount", "USD 1,234.50", "1234.50"), ("amount", "$5", "5"), ("amount", "1.234,50", None), ("amount", "err", None),
    ("transaction_date", "2026/03/04", "2026-03-04"), ("transaction_date", "04 Mar 2026", "2026-03-04"),
    ("transaction_date", "03/04/2026", None), ("transaction_date", "2026-13-40", None),
    ("payment_method", "Credit Card", "card"), ("payment_method", " CASH ", "cash"), ("payment_method", "crypto", None),
])
def test_normalisation_is_lossless_or_refused(column, raw, expected):
    assert normalise_value(raw, load_config().contract.columns[column]) == expected
