"""SQLite persistence: output tables, incidents and the audit trail."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

import pandas as pd

from .config import Contract
from .models import BatchStatus, utc_now

_SQL_TYPES = {"string": "TEXT", "date": "TEXT", "integer": "INTEGER", "float": "REAL"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ingestion_history(
  id INTEGER PRIMARY KEY, batch_id TEXT, source_name TEXT, sha256 TEXT, file_format TEXT,
  ingested_at TEXT, received_records INTEGER, corrupt_records INTEGER, outcome TEXT);
CREATE TABLE IF NOT EXISTS batches(
  batch_id TEXT PRIMARY KEY, source_name TEXT, raw_path TEXT, sha256 TEXT, mode TEXT, status TEXT,
  started_at TEXT, finished_at TEXT, received INTEGER, loaded INTEGER DEFAULT 0,
  quarantined INTEGER DEFAULT 0, duplicates_removed INTEGER DEFAULT 0,
  detection_ms REAL, recovery_ms REAL, total_ms REAL, baseline_eligible INTEGER DEFAULT 0, error TEXT);
CREATE TABLE IF NOT EXISTS batch_metrics(
  batch_id TEXT PRIMARY KEY, recorded_at TEXT, row_count INTEGER, profile TEXT);
CREATE TABLE IF NOT EXISTS schema_observations(
  id INTEGER PRIMARY KEY, batch_id TEXT, observed_at TEXT, contract_version INTEGER,
  observed_schema TEXT, differences TEXT);
CREATE TABLE IF NOT EXISTS quality_findings(
  id INTEGER PRIMARY KEY, batch_id TEXT, code TEXT, column_name TEXT, affected INTEGER,
  ratio REAL, strength REAL, message TEXT, details TEXT);
CREATE TABLE IF NOT EXISTS incidents(
  incident_id TEXT PRIMARY KEY, batch_id TEXT, detected_at TEXT, category TEXT, root_cause TEXT,
  severity TEXT, confidence REAL, affected INTEGER, columns TEXT, evidence TEXT, explanation TEXT,
  recommended_action TEXT, strategy TEXT, status TEXT, retry_count INTEGER, recovery_ms REAL,
  records_recovered INTEGER, records_quarantined INTEGER, verification TEXT, note TEXT, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS recovery_attempts(
  id INTEGER PRIMARY KEY, incident_id TEXT, batch_id TEXT, attempt INTEGER, strategy TEXT,
  attempted_at TEXT, duration_ms REAL, outcome TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS transformations(
  id INTEGER PRIMARY KEY, batch_id TEXT, incident_id TEXT, strategy TEXT, column_name TEXT,
  records INTEGER, description TEXT, applied_at TEXT);
CREATE TABLE IF NOT EXISTS record_changes(
  batch_id TEXT, incident_id TEXT, row_number INTEGER, column_name TEXT, old_value TEXT, new_value TEXT);
CREATE TABLE IF NOT EXISTS quarantine_records(
  id INTEGER PRIMARY KEY, batch_id TEXT, incident_id TEXT, row_number INTEGER, disposition TEXT,
  reason TEXT, payload TEXT, stored_at TEXT);
CREATE TABLE IF NOT EXISTS verification_checks(
  id INTEGER PRIMARY KEY, batch_id TEXT, check_name TEXT, passed INTEGER, expected TEXT,
  actual TEXT, checked_at TEXT);
CREATE TABLE IF NOT EXISTS failure_injections(
  id INTEGER PRIMARY KEY, batch_id TEXT, scenario_id TEXT, variant TEXT, category TEXT, seed INTEGER,
  affected INTEGER, config TEXT, expected_causes TEXT, actual_causes TEXT, expected_status TEXT,
  actual_status TEXT, detection_match INTEGER, recovery_match INTEGER, recorded_at TEXT);
CREATE INDEX IF NOT EXISTS ix_incident_batch ON incidents(batch_id);
CREATE INDEX IF NOT EXISTS ix_quarantine_batch ON quarantine_records(batch_id);
CREATE INDEX IF NOT EXISTS ix_changes_batch ON record_changes(batch_id);
CREATE INDEX IF NOT EXISTS ix_checks_batch ON verification_checks(batch_id);
"""


def _plain(value: Any) -> Any:
    if isinstance(value, (dict, list, tuple, set)):
        return json.dumps(sorted(value) if isinstance(value, set) else value, default=str)
    if hasattr(value, "item"):
        return value.item()
    return value


class Database:
    """Thin wrapper around one SQLite connection."""

    def __init__(self, path: Path, contract: Contract, busy_timeout_ms: int = 2000) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.contract = contract
        self.conn = sqlite3.connect(path, timeout=busy_timeout_ms / 1000, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(_SCHEMA)
        columns = ", ".join(f'"{n}" {_SQL_TYPES[c.type]}' for n, c in contract.columns.items())
        for table in ("records_staging", "records_processed"):
            self.conn.execute(
                f"CREATE TABLE IF NOT EXISTS {table}({columns}, batch_id TEXT NOT NULL, source_row INTEGER NOT NULL)"
            )
            self.conn.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_batch ON {table}(batch_id)")
        self.conn.execute(
            f'CREATE INDEX IF NOT EXISTS ix_processed_key ON records_processed("{contract.primary_key}")'
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Commit on success, roll back on any error."""
        try:
            yield self.conn
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def insert(self, table: str, rows: dict[str, Any] | Iterable[dict[str, Any]], *, replace: bool = False) -> None:
        rows = [rows] if isinstance(rows, dict) else list(rows)
        if not rows:
            return
        columns = list(rows[0])
        verb = "INSERT OR REPLACE" if replace else "INSERT"
        sql = f"{verb} INTO {table}({', '.join(columns)}) VALUES({', '.join('?' * len(columns))})"
        self.conn.executemany(sql, [tuple(_plain(r[c]) for c in columns) for r in rows])

    def update(self, table: str, key: str, key_value: Any, **values: Any) -> None:
        assignments = ", ".join(f"{c}=?" for c in values)
        self.conn.execute(
            f"UPDATE {table} SET {assignments} WHERE {key}=?",
            [*(_plain(v) for v in values.values()), key_value],
        )

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        row = self.conn.execute(sql, tuple(params)).fetchone()
        return None if row is None else row[0]

    def rows(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, tuple(params))]

    def frame(self, sql: str, params: Iterable[Any] = ()) -> pd.DataFrame:
        cursor = self.conn.execute(sql, tuple(params))
        return pd.DataFrame([tuple(r) for r in cursor], columns=[d[0] for d in cursor.description])

    # -- domain queries -------------------------------------------------

    def batch(self, batch_id: str) -> dict[str, Any] | None:
        found = self.rows("SELECT * FROM batches WHERE batch_id=?", (batch_id,))
        return found[0] if found else None

    def baseline_profiles(self, window: int) -> list[dict[str, Any]]:
        """Profiles of the most recent batches that are trusted as normal."""
        rows = self.rows(
            """SELECT m.profile FROM batch_metrics m JOIN batches b USING(batch_id)
               WHERE b.baseline_eligible=1 ORDER BY b.rowid DESC LIMIT ?""",
            (window,),
        )
        return [json.loads(r["profile"]) for r in rows]

    def existing_records(self, keys: list[str], exclude_batch: str) -> pd.DataFrame:
        """Rows already loaded by other batches that share the given keys."""
        pk = self.contract.primary_key
        self.conn.execute("CREATE TEMP TABLE IF NOT EXISTS lookup_keys(k TEXT PRIMARY KEY)")
        self.conn.execute("DELETE FROM lookup_keys")
        self.conn.executemany("INSERT OR IGNORE INTO lookup_keys VALUES(?)", ((k,) for k in keys))
        columns = ", ".join(f'r."{c}"' for c in self.contract.column_names)
        found = self.frame(
            f'SELECT {columns} FROM lookup_keys l JOIN records_processed r ON r."{pk}"=l.k WHERE r.batch_id<>?',
            (exclude_batch,),
        )
        self.conn.commit()
        return found

    def rollback_interrupted(self) -> list[str]:
        """Undo batches left mid-run by a crashed process."""
        ids = [r["batch_id"] for r in self.rows("SELECT batch_id FROM batches WHERE status=?", (BatchStatus.PROCESSING,))]
        with self.transaction():
            for batch_id in ids:
                for table in ("records_staging", "records_processed", "quarantine_records", "record_changes"):
                    self.conn.execute(f"DELETE FROM {table} WHERE batch_id=?", (batch_id,))
                self.update("batches", "batch_id", batch_id, status=BatchStatus.INTERRUPTED,
                            finished_at=utc_now(), loaded=0, error="process ended before completion")
                self.conn.execute(
                    "UPDATE incidents SET status='FAILED', note='process ended before completion' "
                    "WHERE batch_id=? AND status='DETECTED'", (batch_id,))
        return ids
