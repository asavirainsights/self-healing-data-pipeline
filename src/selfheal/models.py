"""Domain objects shared by the pipeline components."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class BatchStatus:
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"        # loaded, no recovery needed
    RECOVERED = "RECOVERED"        # loaded after verified recovery
    HELD = "HELD"                  # nothing loaded, waiting for an operator
    REJECTED = "REJECTED"          # input unusable, nothing loaded
    BLOCKED = "BLOCKED"            # detect-only mode: problem found, no recovery
    FAILED = "FAILED"              # processing or verification failed, output rolled back
    INTERRUPTED = "INTERRUPTED"    # process died mid-run, output rolled back

    LOADED = (COMPLETED, RECOVERED)
    FINAL = (COMPLETED, RECOVERED, HELD, REJECTED, BLOCKED)


class IncidentStatus:
    DETECTED = "DETECTED"
    RECOVERED = "RECOVERED"
    CONTAINED = "CONTAINED"        # unsafe to repair automatically; batch kept out of the output
    FAILED = "FAILED"
    RESOLVED_MANUALLY = "RESOLVED_MANUALLY"


class Severity:
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"
    ORDER = (LOW, MEDIUM, HIGH, CRITICAL)

    @classmethod
    def raise_one(cls, level: str) -> str:
        return cls.ORDER[min(cls.ORDER.index(level) + 1, len(cls.ORDER) - 1)]


@dataclass
class CorruptRow:
    row_number: int
    raw_text: str
    reason: str


@dataclass
class Batch:
    """One ingested file. The frame index is the source row number (1-based)."""

    batch_id: str
    source_name: str
    raw_path: str
    sha256: str
    file_format: str
    ingested_at: str
    received_records: int
    frame: pd.DataFrame
    corrupt_rows: list[CorruptRow] = field(default_factory=list)
    unreadable_reason: str | None = None


@dataclass
class Finding:
    """One observed symptom. Findings are evidence; they are not diagnoses."""

    code: str
    message: str
    column: str | None = None
    affected: int = 0
    ratio: float = 0.0
    strength: float = 1.0
    rows: np.ndarray | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def as_evidence(self) -> dict[str, Any]:
        return {
            "signal": self.code,
            "column": self.column,
            "message": self.message,
            "affected": int(self.affected),
            "ratio": round(float(self.ratio), 6),
            "strength": round(float(self.strength), 4),
            "details": self.details,
        }


@dataclass
class Incident:
    """A diagnosed problem."""

    batch_id: str
    root_cause: str
    category: str
    severity: str
    confidence: float
    findings: list[Finding]
    columns: list[str]
    affected: int
    recommended_action: str
    explanation: str
    incident_id: str = field(default_factory=lambda: "INC-" + uuid.uuid4().hex[:10])
    detected_at: str = field(default_factory=utc_now)
    status: str = IncidentStatus.DETECTED
    strategy: str | None = None
    retry_count: int = 0
    recovery_ms: float | None = None
    records_recovered: int = 0
    records_quarantined: int = 0
    verification: str = "NOT_RUN"
    note: str = ""

    def row_numbers(self) -> np.ndarray:
        parts = [f.rows for f in self.findings if f.rows is not None]
        return np.unique(np.concatenate(parts)) if parts else np.array([], dtype=int)


@dataclass
class SetAside:
    """A row removed from the output but kept accessible."""

    row_number: int
    reason: str
    disposition: str               # QUARANTINED or DUPLICATE_REMOVED
    payload: str
    incident_id: str


@dataclass
class CheckResult:
    name: str
    passed: bool
    expected: Any
    actual: Any


@dataclass
class BatchResult:
    """What happened to one file."""

    batch_id: str
    status: str
    mode: str
    received: int = 0
    loaded: int = 0
    quarantined: int = 0
    duplicates_removed: int = 0
    incidents: list[Incident] = field(default_factory=list)
    checks: list[CheckResult] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    detection_ms: float = 0.0
    recovery_ms: float | None = None
    total_ms: float = 0.0
    skipped: bool = False
    error: str | None = None

    @property
    def causes(self) -> set[str]:
        return {i.root_cause for i in self.incidents}
