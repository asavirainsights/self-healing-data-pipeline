"""Run every detector on a batch and collect the evidence."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from .anomaly import build_profile, detect_anomalies
from .config import AppConfig
from .database import Database
from .models import Batch, Finding
from .schema_drift import SchemaDifference, compare_schema, observed_schema
from .validation import ValidationContext, find_duplicates, rules_from_contract, validate_rows


@dataclass
class DetectionReport:
    findings: list[Finding] = field(default_factory=list)
    differences: list[SchemaDifference] = field(default_factory=list)
    schema: dict[str, str] = field(default_factory=dict)
    profile: dict[str, Any] | None = None


class Detector:
    """Combines ingestion, schema, rule and statistical evidence."""

    def __init__(self, config: AppConfig, db: Database) -> None:
        self.config = config
        self.db = db
        self.rules = rules_from_contract(config.contract)

    def inspect(self, batch: Batch) -> DetectionReport:
        """Return all symptoms found in a batch."""
        report = DetectionReport()
        if batch.unreadable_reason:
            report.findings.append(Finding("ingest.unreadable", batch.unreadable_reason, None,
                                           batch.received_records, 1.0))
            return report
        if batch.corrupt_rows:
            count = len(batch.corrupt_rows)
            report.findings.append(Finding(
                "ingest.corrupt_rows", f"{count} rows could not be parsed", None, count,
                count / max(batch.received_records, 1),
                rows=np.array([r.row_number for r in batch.corrupt_rows]),
                details={"samples": sorted({r.reason for r in batch.corrupt_rows})[:3]}))
        ctx = ValidationContext(batch.frame, self.config.contract)
        schema_findings, report.differences = compare_schema(ctx, self.config.settings["schema"])
        report.schema = observed_schema(batch.frame)
        report.findings += schema_findings
        row_findings = validate_rows(ctx, self.rules)
        report.findings += row_findings
        invalid = np.concatenate([f.rows for f in row_findings]) if row_findings else None

        pk = self.config.contract.primary_key
        existing = None
        if pk in batch.frame.columns:
            existing = self.db.existing_records(batch.frame[pk].dropna().tolist(), batch.batch_id)
        duplicates = find_duplicates(ctx, existing, invalid)
        report.findings += duplicates

        # For a conflict, only the surplus rows count as duplicates of a key.
        copies = sum(f.affected for f in duplicates if f.code != "quality.duplicate_conflict")
        settings = self.config.settings["anomaly"]
        report.profile = build_profile(ctx, batch.received_records, copies, settings["outlier_iqr_multiplier"])
        history = self.db.baseline_profiles(settings["window"])
        report.findings += detect_anomalies(ctx, report.profile, history, settings, copies)
        return report

    def differences_as_dicts(self, report: DetectionReport) -> list[dict[str, Any]]:
        return [asdict(d) for d in report.differences]
