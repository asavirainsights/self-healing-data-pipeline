"""Pipeline orchestration: ingest, detect, diagnose, recover, load, verify."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any


from .config import DEFAULT_WORKSPACE, AppConfig, load_config
from .database import Database
from .detection import DetectionReport, Detector
from .ingestion import IngestionError, read_batch
from .loader import Hooks, Loader, NoFaults, classify_error
from .logging_setup import close_logger, get_logger, log
from .models import (Batch, BatchResult, BatchStatus, Finding, Incident, IncidentStatus, Severity, utc_now)
from .recovery.engine import Decision, RecoveryEngine, RepairResult
from .recovery.strategies import WorkingCopy
from .root_cause import RootCauseClassifier
from .verification import Verifier

SELF_HEALING = "self_healing"
DETECT_ONLY = "detect_only"


class Pipeline:
    """Processes files into a workspace (raw files, SQLite database and log)."""

    def __init__(self, workspace: Path = DEFAULT_WORKSPACE, config: AppConfig | None = None, mode: str = SELF_HEALING) -> None:
        if mode not in (SELF_HEALING, DETECT_ONLY):
            raise ValueError(f"unknown mode: {mode}")
        self.workspace = Path(workspace)
        self.config = config or load_config()
        self.mode = mode
        self.raw_dir = self.workspace / "raw"
        self.logger = get_logger(self.workspace)
        settings = self.config.settings
        self.db = Database(self.workspace / "pipeline.db", self.config.contract, settings["storage"]["sqlite_busy_timeout_ms"])
        self.detector = Detector(self.config, self.db)
        self.classifier = RootCauseClassifier(self.config)
        self.engine = RecoveryEngine(self.config)
        self.loader = Loader(self.db, settings["storage"]["chunk_size"])
        self.verifier = Verifier(self.db)
        for batch_id in self.db.rollback_interrupted():
            log(self.logger, "interrupted_batch_rolled_back", logging.WARNING, batch_id=batch_id)

    def __enter__(self) -> "Pipeline":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.db.close()
        close_logger(self.logger)

    # -- public operations ----------------------------------------------

    def process_file(self, path: Path, hooks: Hooks | None = None) -> BatchResult:
        """Process one file. A file whose content was already handled is skipped."""
        return self._process(Path(path), hooks or NoFaults(), frozenset())

    def process_directory(self, directory: Path) -> list[BatchResult]:
        """Process every supported file in name order. One bad file does not stop the rest."""
        results = []
        for path in sorted(p for p in Path(directory).iterdir() if p.is_file()):
            try:
                results.append(self.process_file(path))
            except IngestionError as exc:
                log(self.logger, "file_refused", logging.ERROR, file=path.name, error=str(exc))
                results.append(BatchResult("", BatchStatus.REJECTED, self.mode, error=f"{path.name}: {exc}"))
        return results

    def release(self, batch_id: str) -> BatchResult:
        """Load a held batch after an operator confirmed that the data is genuine.

        Only causes marked `releasable` can be approved. All other checks and
        repairs still apply.
        """
        batch = self.db.batch(batch_id)
        if not batch or batch["status"] != BatchStatus.HELD:
            raise ValueError(f"{batch_id} is not a held batch")
        old = self.db.rows("SELECT incident_id, root_cause, strategy FROM incidents WHERE batch_id=? AND status=?",
                           (batch_id, IncidentStatus.CONTAINED))
        blocking = {i["root_cause"] for i in old if i["strategy"] == "hold_batch"}
        fixed = {c for c in blocking if not self.config.policies[c].get("releasable")}
        if fixed:
            raise ValueError(f"cannot be released, the data itself is unusable: {', '.join(sorted(fixed))}")
        result = self._process(Path(batch["raw_path"]), NoFaults(), frozenset(blocking))
        if result.status in BatchStatus.LOADED:
            with self.db.transaction():
                for row in old:
                    self.db.update("incidents", "incident_id", row["incident_id"], status=IncidentStatus.RESOLVED_MANUALLY,
                                   note="batch released by operator", resolved_at=utc_now())
        return result

    # -- processing -----------------------------------------------------

    def _process(self, path: Path, hooks: Hooks, approved: frozenset[str]) -> BatchResult:
        started = time.perf_counter()
        batch = read_batch(path, self.config.contract, self.raw_dir, self.config.settings["ingestion"]["max_file_mb"])
        previous = self.db.batch(batch.batch_id)
        skip = previous is not None and previous["status"] in BatchStatus.FINAL and not approved
        with self.db.transaction():
            self.db.insert("ingestion_history", {
                "batch_id": batch.batch_id, "source_name": batch.source_name, "sha256": batch.sha256,
                "file_format": batch.file_format, "ingested_at": batch.ingested_at,
                "received_records": batch.received_records, "corrupt_records": len(batch.corrupt_rows),
                "outcome": "SKIPPED_ALREADY_HANDLED" if skip else "ACCEPTED"})
            if not skip:
                self.db.insert("batches", {
                    "batch_id": batch.batch_id, "source_name": batch.source_name, "raw_path": batch.raw_path,
                    "sha256": batch.sha256, "mode": self.mode, "status": BatchStatus.PROCESSING,
                    "started_at": utc_now(), "received": batch.received_records}, replace=True)
        if skip:
            log(self.logger, "batch_skipped", batch_id=batch.batch_id, previous_status=previous["status"])
            return BatchResult(batch.batch_id, previous["status"], self.mode, received=batch.received_records,
                               loaded=previous["loaded"], skipped=True)

        result = BatchResult(batch.batch_id, BatchStatus.PROCESSING, self.mode, received=batch.received_records)
        try:
            self._run(batch, hooks, approved, result, started)
        except Exception as exc:
            # A defect in the pipeline itself: undo everything, record it, and let the caller see it.
            self._undo(batch.batch_id)
            result.status, result.error = BatchStatus.FAILED, f"{type(exc).__name__}: {exc}"
            for incident in result.incidents:
                incident.status = IncidentStatus.FAILED
            self._finish(batch, result, None, started)
            log(self.logger, "pipeline_error", logging.ERROR, batch_id=batch.batch_id, error=result.error)
            raise
        return result

    def _run(self, batch: Batch, hooks: Hooks, approved: frozenset[str], result: BatchResult, started: float) -> None:
        detect_start = time.perf_counter()
        report = self.detector.inspect(batch)
        incidents = self.classifier.diagnose(batch.batch_id, report.findings, batch.received_records)
        incidents = [i for i in incidents if i.root_cause not in approved]
        result.findings, result.incidents = report.findings, incidents
        self._store_detection(batch, report, incidents)
        detected = time.perf_counter()
        result.detection_ms = (detected - detect_start) * 1000

        if self.mode == DETECT_ONLY:
            self._run_detect_only(batch, hooks, result)
        else:
            self._run_self_healing(batch, hooks, approved, result, detected)
        self._finish(batch, result, report, started)

    def _run_detect_only(self, batch: Batch, hooks: Hooks, result: BatchResult) -> None:
        """Stop at the first real problem. Low-severity incidents only raise a warning."""
        if any(i.severity != Severity.LOW for i in result.incidents):
            result.status = BatchStatus.BLOCKED
            return
        frame = batch.frame.reindex(columns=self.config.contract.column_names)
        try:
            self.loader.stage(batch.batch_id, frame, hooks, 1)
            result.loaded = self.loader.publish(batch.batch_id, hooks, 1)
            result.status = BatchStatus.COMPLETED
        except Exception as exc:
            self.loader.rollback(batch.batch_id)
            self._add_processing_incident(batch, result, exc)
            result.status, result.error = BatchStatus.FAILED, str(exc)

    def _run_self_healing(
        self, batch: Batch, hooks: Hooks, approved: frozenset[str], result: BatchResult, detected: float
    ) -> None:
        copy = WorkingCopy.from_batch(batch, self.config.contract)
        repair = self._repair_until_stable(batch, copy, result, approved)
        if not repair.applied:
            rejected = any(d.strategy == "reject_input" for d in repair.blocked_by)
            result.status = BatchStatus.REJECTED if rejected else BatchStatus.HELD
            blocking = {id(d.incident) for d in repair.blocked_by}
            for incident in result.incidents:
                incident.status = IncidentStatus.CONTAINED
                incident.records_recovered = incident.records_quarantined = 0
                incident.verification = "NOT_APPLICABLE"
                if id(incident) not in blocking:
                    incident.note = "not applied: the batch is held because of another incident"
            return
        self._store_audit(batch.batch_id, copy)
        first_failure = self._load_with_retry(batch, copy, hooks, result)
        done = time.perf_counter()
        for incident in result.incidents:
            origin = first_failure if incident.category in ("processing_failure", "storage_issue") else detected
            incident.recovery_ms = (done - (origin or detected)) * 1000
        if result.incidents:
            result.recovery_ms = max(i.recovery_ms for i in result.incidents)

    def _repair_until_stable(
        self, batch: Batch, copy: WorkingCopy, result: BatchResult, approved: frozenset[str]
    ) -> RepairResult:
        """Repair, then inspect again when a repair may have exposed hidden problems.

        Renaming a column, for example, makes the missing values inside it visible.
        """
        pending = result.incidents
        for _ in range(self.config.settings["recovery"]["max_passes"]):
            repair = self.engine.repair(copy, pending)
            self._store_attempts(repair.attempts)
            if not repair.applied or not repair.reveals:
                break
            findings = self.detector.inspect(copy.as_batch(batch)).findings
            pending = [i for i in self.classifier.diagnose(batch.batch_id, findings, batch.received_records)
                       if i.root_cause not in approved]
            if not pending:
                break
            result.findings = result.findings + findings
            result.incidents = result.incidents + pending
            with self.db.transaction():
                self._store_findings(batch.batch_id, findings)
                for incident in pending:
                    self._store_incident(incident)
        else:
            # Repairs keep exposing new problems: stop and leave the batch to a person.
            for incident in pending:
                incident.strategy, incident.note = "hold_batch", "not stable after the maximum number of repair passes"
            return RepairResult(False, blocked_by=[
                Decision(i, "hold_batch", "manual", False, i.note) for i in pending])
        return repair

    def _load_with_retry(self, batch: Batch, copy: WorkingCopy, hooks: Hooks, result: BatchResult) -> float | None:
        """Stage, verify and publish, retrying after transient faults. Returns the time of the first failure."""
        frame = copy.frame.reindex(columns=self.config.contract.column_names)
        settings = self.config.settings["processing"]
        incident: Incident | None = None
        first_failure: float | None = None
        attempt = 0
        while True:
            attempt += 1
            attempt_start = time.perf_counter()
            try:
                self.loader.stage(batch.batch_id, frame, hooks, attempt)
                result.checks = self.verifier.verify(batch, len(frame))
                if all(c.passed for c in result.checks):
                    result.loaded = self.loader.publish(batch.batch_id, hooks, attempt)
                    result.checks.append(self.verifier.verify_published(batch.batch_id, len(frame)))
            except Exception as exc:
                removed = self.loader.rollback(batch.batch_id)
                result.checks = []
                first_failure = first_failure or time.perf_counter()
                if incident is None or incident.findings[0].code != classify_error(exc):
                    incident = self._add_processing_incident(batch, result, exc)
                retryable = self.engine.decide(incident, batch.received_records).safe
                retry = retryable and attempt <= settings["max_retries"]
                self._store_attempts([{
                    "incident_id": incident.incident_id, "batch_id": batch.batch_id, "attempt": attempt,
                    "strategy": incident.strategy, "duration_ms": (time.perf_counter() - attempt_start) * 1000,
                    "outcome": "ROLLED_BACK_WILL_RETRY" if retry else "ROLLED_BACK_GAVE_UP",
                    "detail": f"{exc} ({removed} partial rows removed)"}])
                log(self.logger, "load_failed", logging.WARNING, batch_id=batch.batch_id, attempt=attempt,
                    error=str(exc), partial_rows_removed=removed, will_retry=retry)
                if not retry:
                    self._undo(batch.batch_id)
                    result.status, result.error = BatchStatus.FAILED, str(exc)
                    self._mark(result, IncidentStatus.FAILED, "NOT_RUN")
                    return first_failure
                incident.retry_count += 1
                time.sleep(min(settings["backoff_base_seconds"] * 2 ** (incident.retry_count - 1), settings["backoff_max_seconds"]))
                continue
            break

        if not all(c.passed for c in result.checks):
            failed = ", ".join(c.name for c in result.checks if not c.passed)
            self._undo(batch.batch_id)
            result.loaded = 0
            result.status, result.error = BatchStatus.FAILED, f"verification failed: {failed}"
            self._mark(result, IncidentStatus.FAILED, "FAILED")
            log(self.logger, "verification_failed", logging.ERROR, batch_id=batch.batch_id, checks=failed)
            return first_failure

        for item in result.incidents:
            if item.category in ("processing_failure", "storage_issue"):
                item.records_recovered = item.affected
                item.note = f"succeeded on attempt {attempt}"
        if incident is not None:
            self._store_attempts([{
                "incident_id": incident.incident_id, "batch_id": batch.batch_id, "attempt": attempt,
                "strategy": incident.strategy, "duration_ms": (time.perf_counter() - attempt_start) * 1000,
                "outcome": "SUCCEEDED", "detail": f"published {result.loaded} rows"}])
        self._mark(result, IncidentStatus.RECOVERED, "PASSED")
        result.quarantined = sum(s.disposition == "QUARANTINED" for s in copy.set_aside)
        result.duplicates_removed = len(copy.set_aside) - result.quarantined
        result.status = BatchStatus.RECOVERED if result.incidents else BatchStatus.COMPLETED
        return first_failure

    # -- helpers --------------------------------------------------------

    def _add_processing_incident(self, batch: Batch, result: BatchResult, exc: Exception) -> Incident:
        finding = Finding(classify_error(exc), f"{type(exc).__name__}: {exc}", affected=batch.received_records, ratio=1.0)
        incident = self.classifier.diagnose(batch.batch_id, [finding], batch.received_records)[0]
        incident.strategy = self.engine.decide(incident, batch.received_records).strategy if self.mode == SELF_HEALING else None
        result.findings.append(finding)
        result.incidents.append(incident)
        with self.db.transaction():
            self._store_findings(batch.batch_id, [finding])
            self._store_incident(incident)
        return incident

    @staticmethod
    def _mark(result: BatchResult, status: str, verification: str) -> None:
        for incident in result.incidents:
            incident.status, incident.verification = status, verification
            if status == IncidentStatus.FAILED:
                incident.records_recovered = incident.records_quarantined = 0

    def _undo(self, batch_id: str) -> None:
        """Remove all output and audit rows that describe output which no longer exists."""
        self.loader.rollback(batch_id)
        with self.db.transaction() as conn:
            for table in ("quarantine_records", "record_changes", "transformations"):
                conn.execute(f"DELETE FROM {table} WHERE batch_id=?", (batch_id,))

    def _store_detection(self, batch: Batch, report: DetectionReport, incidents: list[Incident]) -> None:
        now = utc_now()
        with self.db.transaction():
            for table in ("quality_findings", "schema_observations", "verification_checks"):
                self.db.conn.execute(f"DELETE FROM {table} WHERE batch_id=?", (batch.batch_id,))
            if report.profile:
                self.db.insert("batch_metrics", {"batch_id": batch.batch_id, "recorded_at": now,
                                                 "row_count": batch.received_records, "profile": report.profile}, replace=True)
            self.db.insert("schema_observations", {
                "batch_id": batch.batch_id, "observed_at": now, "contract_version": self.config.contract.version,
                "observed_schema": report.schema, "differences": self.detector.differences_as_dicts(report)})
            self._store_findings(batch.batch_id, report.findings)
            for incident in incidents:
                self._store_incident(incident)
                log(self.logger, "incident_detected", logging.WARNING, batch_id=batch.batch_id,
                    incident_id=incident.incident_id, root_cause=incident.root_cause, severity=incident.severity)

    def _store_findings(self, batch_id: str, findings: list[Finding]) -> None:
        self.db.insert("quality_findings", [
            {"batch_id": batch_id, "code": f.code, "column_name": f.column, "affected": f.affected,
             "ratio": f.ratio, "strength": f.strength, "message": f.message, "details": f.details} for f in findings])

    def _store_incident(self, incident: Incident) -> None:
        self.db.insert("incidents", {
            "incident_id": incident.incident_id, "batch_id": incident.batch_id, "detected_at": incident.detected_at,
            "category": incident.category, "root_cause": incident.root_cause, "severity": incident.severity,
            "confidence": incident.confidence, "affected": incident.affected, "columns": incident.columns,
            "evidence": [f.as_evidence() for f in incident.findings], "explanation": incident.explanation,
            "recommended_action": incident.recommended_action, "strategy": incident.strategy,
            "status": incident.status, "retry_count": 0, "records_recovered": 0, "records_quarantined": 0,
            "verification": incident.verification, "note": incident.note})

    def _store_attempts(self, attempts: list[dict[str, Any]]) -> None:
        with self.db.transaction():
            self.db.insert("recovery_attempts", [{**a, "attempted_at": utc_now()} for a in attempts])

    def _store_audit(self, batch_id: str, copy: WorkingCopy) -> None:
        now = utc_now()
        with self.db.transaction() as conn:
            for table in ("quarantine_records", "record_changes", "transformations"):
                conn.execute(f"DELETE FROM {table} WHERE batch_id=?", (batch_id,))
            self.db.insert("quarantine_records", [
                {"batch_id": batch_id, "incident_id": s.incident_id, "row_number": s.row_number,
                 "disposition": s.disposition, "reason": s.reason, "payload": s.payload, "stored_at": now}
                for s in copy.set_aside])
            self.db.insert("record_changes", copy.changes)
            self.db.insert("transformations", [{**t, "applied_at": now} for t in copy.transformations])

    def _finish(self, batch: Batch, result: BatchResult, report: DetectionReport | None, started: float) -> None:
        """Persist the final state of the batch and its incidents."""
        now = utc_now()
        trusted = result.status in BatchStatus.LOADED and all(
            i.severity == Severity.LOW or i.category in ("processing_failure", "storage_issue") for i in result.incidents)
        result.total_ms = (time.perf_counter() - started) * 1000
        with self.db.transaction():
            for incident in result.incidents:
                self.db.update(
                    "incidents", "incident_id", incident.incident_id, strategy=incident.strategy, status=incident.status,
                    retry_count=incident.retry_count, recovery_ms=incident.recovery_ms,
                    records_recovered=incident.records_recovered, records_quarantined=incident.records_quarantined,
                    verification=incident.verification, note=incident.note,
                    resolved_at=now if incident.status == IncidentStatus.RECOVERED else None)
            self.db.insert("verification_checks", [
                {"batch_id": batch.batch_id, "check_name": c.name, "passed": int(c.passed),
                 "expected": str(c.expected), "actual": str(c.actual), "checked_at": now} for c in result.checks])
            self.db.update(
                "batches", "batch_id", batch.batch_id, status=result.status, finished_at=now, loaded=result.loaded,
                quarantined=result.quarantined, duplicates_removed=result.duplicates_removed,
                detection_ms=result.detection_ms, recovery_ms=result.recovery_ms, total_ms=result.total_ms,
                baseline_eligible=int(trusted and report is not None), error=result.error)
        log(self.logger, "batch_finished", batch_id=batch.batch_id, status=result.status, received=result.received,
            loaded=result.loaded, quarantined=result.quarantined, total_ms=round(result.total_ms, 1))
