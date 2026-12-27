"""Read-only queries behind the dashboard. Every number shown comes from here."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from ..config import DEFAULT_WORKSPACE, PROJECT_ROOT, load_config
from ..database import Database

RESULTS = PROJECT_ROOT / "results"


def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Open, query, close. Streamlit reruns on many threads, so no connection is shared."""
    db = Database(DEFAULT_WORKSPACE / "pipeline.db", load_config().contract)
    try:
        return db.frame(sql, params)
    finally:
        db.close()


def batches() -> pd.DataFrame:
    frame = query("SELECT rowid AS sequence, * FROM batches ORDER BY rowid")
    frame["started_at"] = pd.to_datetime(frame["started_at"], format="ISO8601")
    return frame


def incidents() -> pd.DataFrame:
    frame = query("SELECT * FROM incidents ORDER BY rowid DESC")
    frame["detected_at"] = pd.to_datetime(frame["detected_at"], format="ISO8601")
    return frame


def findings() -> pd.DataFrame:
    return query("""SELECT b.rowid AS sequence, f.batch_id, f.code, f.column_name, f.affected, f.ratio, f.message
                    FROM quality_findings f JOIN batches b USING(batch_id) ORDER BY b.rowid, f.id""")


def profiles() -> pd.DataFrame:
    """Missing and duplicate shares per batch, unpacked from the stored profiles."""
    raw = query("SELECT b.rowid AS sequence, m.batch_id, m.profile FROM batch_metrics m JOIN batches b USING(batch_id) ORDER BY b.rowid")
    rows = []
    for item in raw.itertuples():
        profile = json.loads(item.profile)
        rows.append({"sequence": item.sequence, "batch_id": item.batch_id, "duplicates": profile["duplicate_ratio"],
                     **{f"missing:{k}": v for k, v in profile["missing"].items()}})
    return pd.DataFrame(rows)


def schema_changes() -> pd.DataFrame:
    raw = query("SELECT batch_id, observed_at, differences FROM schema_observations WHERE differences<>'[]' ORDER BY id DESC")
    rows = [{"batch_id": r.batch_id, "observed_at": r.observed_at, **d} for r in raw.itertuples() for d in json.loads(r.differences)]
    return pd.DataFrame(rows, columns=["batch_id", "observed_at", "kind", "column", "severity", "breaking", "detail"])


def health(frame: pd.DataFrame, window: int = 20) -> tuple[str, str]:
    """Overall state from the most recent batches."""
    recent = frame.tail(window)
    waiting = int((frame["status"] == "HELD").sum())
    failed = int(recent["status"].isin(["FAILED", "INTERRUPTED"]).sum())
    if failed:
        return "Failing", f"{failed} of the last {len(recent)} batches failed"
    if waiting:
        return "Needs review", f"{waiting} held batch{'es' if waiting != 1 else ''} waiting for a person"
    return "Healthy", f"no failures in the last {len(recent)} batches"


def experiment_summary(folder: Path = RESULTS) -> tuple[dict[str, Any], dict[str, Any]] | None:
    if not (folder / "summary.json").exists():
        return None
    return tuple(json.loads((folder / n).read_text(encoding="utf-8")) for n in ("summary.json", "run_info.json"))
