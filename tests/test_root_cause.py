import numpy as np
import pytest

from selfheal.models import Finding
from selfheal.root_cause import RootCauseClassifier, largest_symptom_diagnosis


def signal(code, column=None, rows=None, strength=1.0, **details):
    rows = None if rows is None else np.array(rows)
    return Finding(code, code, column, 0 if rows is None else len(rows), 0.1, strength, rows, details)


@pytest.fixture
def diagnose(config):
    classifier = RootCauseClassifier(config)
    return lambda *f: classifier.diagnose("B", list(f), 100)


def test_missing_column_explains_the_nulls_it_causes(diagnose):
    incidents = diagnose(signal("quality.null_required", "amount", range(100)), signal("schema.missing_required", "amount"),
                         signal("anomaly.missing_required_rate", "amount"))
    assert [i.root_cause for i in incidents] == ["missing_required_column"]
    assert len(incidents[0].findings) == 3 and incidents[0].confidence == 1.0


def test_nulls_in_another_column_stay_a_separate_incident(diagnose):
    incidents = diagnose(signal("schema.missing_required", "amount"), signal("quality.null_required", "customer_id", [1]))
    assert [i.root_cause for i in incidents] == ["missing_required_column", "missing_required_values"]


def test_rename_takes_precedence_over_missing_plus_added(diagnose):
    incidents = diagnose(signal("schema.missing_required", "customer_id"), signal("schema.column_added", "customer_id"),
                         signal("schema.rename_candidate", "customer_id", strength=0.8))
    assert [i.root_cause for i in incidents] == ["renamed_column"]
    assert incidents[0].confidence == pytest.approx((3 * 0.8 + 1 + 1) / 5)


def test_confidence_reflects_corroboration_and_strength(diagnose):
    alone = diagnose(signal("quality.duplicate_exact", "transaction_id", [1]))[0]
    both = diagnose(signal("quality.duplicate_exact", "transaction_id", [1]), signal("anomaly.duplicate_rate", "transaction_id"))[0]
    weak = diagnose(signal("anomaly.volume_low", strength=0.5))[0]
    assert (alone.confidence, both.confidence, weak.confidence) == (0.75, 1.0, 0.5)


def test_volume_caused_by_copies_is_not_a_second_incident(diagnose):
    incidents = diagnose(signal("quality.duplicate_exact", "transaction_id", [1, 2]), signal("anomaly.volume_from_duplicates"))
    assert [i.root_cause for i in incidents] == ["duplicate_records"]


def test_scale_change_explains_out_of_range_values(diagnose):
    incidents = diagnose(signal("quality.range", "amount", [1, 2]), signal("anomaly.numeric_shift", "amount"))
    assert [i.root_cause for i in incidents] == ["numeric_distribution_shift"]


def test_severity_rises_with_the_share_of_rows(diagnose):
    assert diagnose(signal("quality.range", "amount", range(5)))[0].severity == "MEDIUM"
    assert diagnose(signal("quality.range", "amount", range(40)))[0].severity == "HIGH"


def test_no_findings_no_incidents_and_unknown_signals_surface(diagnose):
    assert diagnose() == []
    assert diagnose(signal("something.new"))[0].root_cause == "unclassified"


def test_every_signal_in_the_code_base_has_a_cause(config):
    """A detector must not emit a signal the knowledge base cannot place."""
    import re
    from pathlib import Path

    import selfheal

    source = "".join(p.read_text(encoding="utf-8") for p in Path(selfheal.__file__).parent.rglob("*.py"))
    emitted = set(re.findall(r'"((?:quality|schema|ingest|processing)\.[a-z_]+)"', source))
    known = {c for cause in config.root_causes for c in [*cause["anchors"], *cause.get("explains", [])]}
    assert emitted - known == set()


def test_largest_symptom_baseline_can_be_fooled(config):
    findings = [signal("schema.missing_required", "amount"), signal("quality.null_required", "amount", range(100))]
    assert largest_symptom_diagnosis(config, findings) == "missing_required_values"
