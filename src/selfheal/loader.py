"""Staged, idempotent loading.

Rows are written to a staging table in committed chunks, so a failure leaves
real partial output that must be rolled back. Publishing replaces the batch in
the output table in a single transaction.
"""

from __future__ import annotations

import sqlite3
from typing import Protocol

import pandas as pd

from .coercion import typed_frame
from .database import Database


class TransientProcessingError(RuntimeError):
    """A failure that may disappear on retry."""


class Hooks(Protocol):
    """Fault injection points. Production runs use `NoFaults`."""

    def before_chunk(self, attempt: int, chunk: int) -> None: ...

    def before_publish(self, attempt: int) -> None: ...


class NoFaults:
    def before_chunk(self, attempt: int, chunk: int) -> None:
        """No fault."""

    def before_publish(self, attempt: int) -> None:
        """No fault."""


def classify_error(exc: Exception) -> str:
    """Map an exception to a processing signal."""
    if isinstance(exc, (TransientProcessingError, TimeoutError, ConnectionError)):
        return "processing.transient_error"
    if isinstance(exc, (sqlite3.OperationalError, OSError)):
        return "processing.storage_error"
    return "processing.error"


class Loader:
    def __init__(self, db: Database, chunk_size: int) -> None:
        self.db = db
        self.chunk_size = chunk_size

    def rows(self, frame: pd.DataFrame, batch_id: str) -> list[tuple]:
        """Convert a text frame to typed tuples in contract order."""
        contract = self.db.contract
        typed = typed_frame(frame, contract.columns)
        columns = []
        for name, spec in contract.columns.items():
            convert = {"integer": int, "float": float}.get(spec.type, str)
            columns.append([None if pd.isna(v) else convert(v) for v in typed[name]])
        return list(zip(*columns, [batch_id] * len(frame), [int(i) for i in frame.index]))

    def stage(self, batch_id: str, frame: pd.DataFrame, hooks: Hooks, attempt: int) -> int:
        """Write a batch to staging, committing after every chunk."""
        rows = self.rows(frame, batch_id)
        marks = ", ".join("?" * (len(self.db.contract.columns) + 2))
        for chunk, start in enumerate(range(0, len(rows), self.chunk_size)):
            hooks.before_chunk(attempt, chunk)
            with self.db.transaction() as conn:
                conn.executemany(f"INSERT INTO records_staging VALUES({marks})", rows[start:start + self.chunk_size])
        return len(rows)

    def publish(self, batch_id: str, hooks: Hooks, attempt: int) -> int:
        """Replace the batch in the output table atomically, then clear staging."""
        hooks.before_publish(attempt)
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM records_processed WHERE batch_id=?", (batch_id,))
            loaded = conn.execute(
                "INSERT INTO records_processed SELECT * FROM records_staging WHERE batch_id=?", (batch_id,)).rowcount
            conn.execute("DELETE FROM records_staging WHERE batch_id=?", (batch_id,))
        return loaded

    def rollback(self, batch_id: str) -> int:
        """Remove partial output. Returns the number of rows removed."""
        with self.db.transaction() as conn:
            staged = conn.execute("DELETE FROM records_staging WHERE batch_id=?", (batch_id,)).rowcount
            published = conn.execute("DELETE FROM records_processed WHERE batch_id=?", (batch_id,)).rowcount
        return staged + published
