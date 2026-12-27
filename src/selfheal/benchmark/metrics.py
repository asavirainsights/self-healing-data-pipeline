"""Metric definitions used by the experiment report."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd


def ratio(part: float, whole: float) -> float | None:
    return round(part / whole, 4) if whole else None


def wilson(successes: int, trials: int, z: float = 1.96) -> list[float] | None:
    """95% Wilson score interval for a proportion."""
    if not trials:
        return None
    p = successes / trials
    centre = p + z * z / (2 * trials)
    margin = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials))
    scale = 1 + z * z / trials
    return [round((centre - margin) / scale, 4), round((centre + margin) / scale, 4)]


def split(text: Any) -> set[str]:
    return set(str(text).split("|")) - {"", "nan"}


def detection_metrics(cases: pd.DataFrame) -> dict[str, Any]:
    """Batch-level detection and cause-level diagnosis quality."""
    injected = cases[cases["variant"] != "clean"]
    clean = cases[cases["variant"] == "clean"]
    tp = int((injected["incidents"] > 0).sum())
    fp = int((clean["incidents"] > 0).sum())
    fn, tn = len(injected) - tp, len(clean) - fp
    precision, recall = ratio(tp, tp + fp), ratio(tp, tp + fn)
    cause_tp = cause_fp = cause_fn = 0
    for _, row in cases.iterrows():
        expected, actual = split(row["expected_causes"]), split(row["actual_causes"])
        cause_tp += len(expected & actual)
        cause_fp += len(actual - expected)
        cause_fn += len(expected - actual)
    cp, cr = ratio(cause_tp, cause_tp + cause_fp), ratio(cause_tp, cause_tp + cause_fn)
    exact = int((injected["expected_causes"] == injected["actual_causes"]).sum())
    single = injected[(injected["incidents"] > 0) & ~injected["expected_causes"].str.contains("|", regex=False)]
    return {
        "injected_batches": len(injected), "clean_batches": len(clean),
        "detected": tp, "missed": fn, "false_positives": fp, "true_negatives": tn,
        "accuracy": ratio(tp + tn, len(cases)), "precision": precision, "recall": recall,
        "recall_ci95": wilson(tp, tp + fn), "false_positive_rate": ratio(fp, len(clean)),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "cause_precision": cp, "cause_recall": cr, "cause_f1": ratio(2 * cause_tp, 2 * cause_tp + cause_fp + cause_fn),
        "exact_diagnosis_rate": ratio(exact, len(injected)),
        "single_cause_detected": len(single),
        "single_cause_accuracy": ratio(int((single["expected_causes"] == single["actual_causes"]).sum()), len(single)),
        "single_cause_accuracy_largest_symptom": ratio(int((single["expected_causes"] == single["naive_cause"]).sum()), len(single)),
    }


def outcome_metrics(cases: pd.DataFrame) -> dict[str, Any]:
    """What happened to injected batches in one mode, judged against the truth."""
    c = cases[cases["variant"] != "clean"]
    truth = int(c["truth_rows"].sum())
    return {
        "injected_batches": len(c),
        "batches_loaded": int(c["status"].isin(["COMPLETED", "RECOVERED"]).sum()),
        "batches_loaded_with_wrong_rows": int((c["wrong"] > 0).sum()),
        "batches_with_partial_output": int(((c["status"] == "FAILED") & (c["output_rows"] > 0)).sum()),
        "rows_expected": truth,
        "rows_correct": int(c["correct"].sum()), "rows_placeholder": int(c["placeholder"].sum()),
        "rows_wrong": int(c["wrong"].sum()), "rows_missing": int(c["missing"].sum()),
        "correct_or_marked_ratio": ratio(int((c["correct"] + c["placeholder"]).sum()), truth),
        "wrong_share_of_output": ratio(int(c["wrong"].sum()), int(c["output_rows"].sum())),
    }


def recovery_metrics(cases: pd.DataFrame, incidents: pd.DataFrame) -> dict[str, Any]:
    """Recovery results for the self-healing run."""
    c = cases[cases["variant"] != "clean"]
    recovered = c[c["status"] == "RECOVERED"]
    designed = c[c["expected_status"] == "RECOVERED"]
    attempted = incidents[incidents["status"].isin(["RECOVERED", "FAILED"])]
    ok = attempted[attempted["status"] == "RECOVERED"]
    return {
        "injected_batches": len(c), "batches_recovered": len(recovered),
        "batches_contained": int(c["status"].isin(["HELD", "REJECTED"]).sum()),
        "batches_failed_safely": int((c["status"] == "FAILED").sum()),
        "batches_undetected": int((c["status"] == "COMPLETED").sum()),
        "automatic_recovery_rate": ratio(len(recovered), len(c)),
        "automatic_recovery_ci95": wilson(len(recovered), len(c)),
        "recoverable_batches": len(designed),
        "recoverable_recovered": int((designed["status"] == "RECOVERED").sum()),
        "recoverable_recovery_rate": ratio(int((designed["status"] == "RECOVERED").sum()), len(designed)),
        "expected_outcome_rate": ratio(int((c["status"] == c["expected_status"]).sum()), len(c)),
        "incident_recovery_attempts": len(attempted), "incident_recoveries_succeeded": len(ok),
        "incident_recoveries_failed": len(attempted) - len(ok),
        "recovery_success_rate": ratio(len(ok), len(attempted)),
        "retries": int(incidents["retry_count"].sum()),
        "records_recovered": int(ok["records_recovered"].sum()),
        "records_quarantined": int(recovered["quarantined"].sum()),
        "duplicates_removed": int(recovered["duplicates_removed"].sum()),
        "mttr_ms": round(float(recovered["recovery_ms"].mean()), 1) if len(recovered) else None,
        "median_recovery_ms": round(float(recovered["recovery_ms"].median()), 1) if len(recovered) else None,
        "p95_recovery_ms": round(float(recovered["recovery_ms"].quantile(0.95)), 1) if len(recovered) else None,
        "mean_detection_ms": round(float(c["detection_ms"].mean()), 1),
    }


def integrity_metrics(cases: pd.DataFrame) -> dict[str, Any]:
    """State of the output table for batches the self-healing run loaded."""
    c = cases[(cases["variant"] != "clean") & cases["status"].isin(["COMPLETED", "RECOVERED"])]
    recovered = c[c["status"] == "RECOVERED"]
    balanced = recovered["received"] == recovered["loaded"] + recovered["quarantined"] + recovered["duplicates_removed"]
    return {
        "recovered_batches": len(recovered),
        "duplicate_keys_after_recovery": int(recovered["out_duplicate_keys"].sum()),
        "missing_required_after_recovery": int(recovered["out_missing_required"].sum()),
        "invalid_values_after_recovery": int(recovered["out_invalid"].sum()),
        "wrong_rows_after_recovery": int(recovered["wrong"].sum()),
        "reconciled_batches": int(balanced.sum()), "reconciliation_rate": ratio(int(balanced.sum()), len(recovered)),
        "verification_pass_rate": ratio(int((recovered["checks_failed"] == 0).sum()), len(recovered)),
        "undetected_batches_loaded": int((c["status"] == "COMPLETED").sum()),
        "wrong_rows_in_undetected_batches": int(c.loc[c["status"] == "COMPLETED", "wrong"].sum()),
    }
