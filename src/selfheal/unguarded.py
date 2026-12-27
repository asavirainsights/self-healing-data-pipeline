"""Comparison baseline: a plain read-and-append job without data checks.

It does what a short pandas script does: read the file, select the expected
columns, append in chunks. It fails when pandas or the column selection fails,
and otherwise loads whatever it was given.
"""

from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

from .database import Database
from .ingestion import content_id
from .loader import Hooks, NoFaults
from .models import BatchResult, BatchStatus

UNGUARDED = "unguarded"


def load_unguarded(db: Database, path: Path, chunk_size: int, hooks: Hooks | None = None) -> BatchResult:
    """Append one CSV file to the output table without validation or rollback."""
    hooks = hooks or NoFaults()
    started = time.perf_counter()
    batch_id, _ = content_id(path.read_bytes())
    result = BatchResult(batch_id, BatchStatus.PROCESSING, UNGUARDED)
    try:
        frame = pd.read_csv(path)
        result.received = len(frame)
        frame = frame[db.contract.column_names].astype(object)
        frame = frame.where(frame.notna(), None)
        rows = [(*row, batch_id, i) for i, row in enumerate(frame.itertuples(index=False, name=None), start=1)]
        marks = ", ".join("?" * (len(db.contract.columns) + 2))
        for chunk, start in enumerate(range(0, len(rows), chunk_size)):
            hooks.before_chunk(1, chunk)
            with db.transaction() as conn:
                conn.executemany(f"INSERT INTO records_processed VALUES({marks})", rows[start:start + chunk_size])
        hooks.before_publish(1)
        result.status = BatchStatus.COMPLETED
    except Exception as exc:  # a real job would crash here; the error is recorded instead
        result.status, result.error = BatchStatus.FAILED, f"{type(exc).__name__}: {exc}"
    result.loaded = db.scalar("SELECT COUNT(*) FROM records_processed WHERE batch_id=?", (batch_id,))
    result.total_ms = (time.perf_counter() - started) * 1000
    return result
