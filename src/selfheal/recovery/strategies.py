"""Recovery strategies that change the working copy of a batch.

Strategies never touch the raw file. Every changed cell and every row that is
set aside is recorded. A strategy raises `UnsafeRecovery` when finishing would
cross a safety limit; the engine then discards the working copy and holds the
batch.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any, Callable

import numpy as np
import pandas as pd

from ..coercion import normalise_value
from ..config import Contract
from ..models import Batch, Incident, SetAside


class UnsafeRecovery(Exception):
    """A safety condition does not hold."""


@dataclass
class WorkingCopy:
    """Mutable copy of a batch plus the audit trail of what was done to it."""

    frame: pd.DataFrame
    contract: Contract
    corrupt: dict[int, str]
    corrupt_reasons: dict[int, str]
    received: int
    set_aside: list[SetAside] = field(default_factory=list)
    changes: list[dict[str, Any]] = field(default_factory=list)
    transformations: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_batch(cls, batch: Batch, contract: Contract) -> "WorkingCopy":
        return cls(
            frame=batch.frame.copy(), contract=contract,
            corrupt={r.row_number: r.raw_text for r in batch.corrupt_rows},
            corrupt_reasons={r.row_number: r.reason for r in batch.corrupt_rows},
            received=batch.received_records)

    def as_batch(self, batch: Batch) -> Batch:
        """View the repaired data as a batch, so it can be inspected again."""
        removed = sum(s.disposition == "DUPLICATE_REMOVED" for s in self.set_aside)
        remaining = [r for r in batch.corrupt_rows if r.row_number in self.corrupt]
        return replace(batch, frame=self.frame, corrupt_rows=remaining, received_records=self.received - removed)

    def remove(self, rows: np.ndarray, incident: Incident, reason: str, disposition: str) -> int:
        """Move rows out of the working copy into the set-aside store."""
        present = self.frame.index.intersection(rows)
        records = self.frame.loc[present].to_dict("records")
        for number, record in zip(present, records):
            self.set_aside.append(SetAside(int(number), reason, disposition,
                                           json.dumps(record), incident.incident_id))
        self.frame = self.frame.drop(index=present)
        return len(present)

    def replace_values(self, column: str, new: pd.Series, incident: Incident) -> int:
        """Write new values into a column and record each cell that changed."""
        if new.empty:
            return 0
        old = self.frame.loc[new.index, column]
        self.changes.extend(
            {"batch_id": incident.batch_id, "incident_id": incident.incident_id, "row_number": int(i),
             "column_name": column, "old_value": o, "new_value": n}
            for i, o, n in zip(new.index, old, new))
        self.frame.loc[new.index, column] = new
        return len(new)

    def record(self, incident: Incident, strategy: str, column: str | None, records: int, text: str) -> None:
        self.transformations.append(
            {"batch_id": incident.batch_id, "incident_id": incident.incident_id, "strategy": strategy,
             "column_name": column, "records": records, "description": text})


@dataclass
class StrategyOutcome:
    recovered: int = 0
    quarantined: int = 0
    note: str = ""


StrategyFunction = Callable[[WorkingCopy, Incident, dict[str, Any]], StrategyOutcome]


@dataclass(frozen=True)
class Strategy:
    name: str
    order: int       # structural repairs first, imputation last
    apply: StrategyFunction
    reveals: bool    # the result may expose problems that were hidden before


STRATEGIES: dict[str, Strategy] = {}


def strategy(name: str, order: int, *, reveals: bool = False) -> Callable[[StrategyFunction], StrategyFunction]:
    def register(func: StrategyFunction) -> StrategyFunction:
        STRATEGIES[name] = Strategy(name, order, func, reveals)
        return func

    return register


@strategy("rename_column", 0, reveals=True)
def rename_column(copy: WorkingCopy, incident: Incident, policy: dict[str, Any]) -> StrategyOutcome:
    """Rename only when the new name is an approved alias. Similarity alone is not enough."""
    names = {f.column: f.details for f in incident.findings if f.code == "schema.rename_candidate"}
    for column, details in names.items():
        if not details["known_alias"]:
            raise UnsafeRecovery(f"{details['new_name']} is not an approved alias of {column}")
        copy.frame = copy.frame.rename(columns={details["new_name"]: column})
        copy.record(incident, "rename_column", column, len(copy.frame), f"{details['new_name']} -> {column}")
    return StrategyOutcome(recovered=len(copy.frame), note="mapped approved alias")


@strategy("ignore_extra_column", 1)
def ignore_extra_column(copy: WorkingCopy, incident: Incident, policy: dict[str, Any]) -> StrategyOutcome:
    """Leave unknown columns out of the output. Their values stay in the raw file."""
    extra = [c for c in incident.columns if c in copy.frame.columns]
    copy.frame = copy.frame.drop(columns=extra)
    for column in extra:
        copy.record(incident, "ignore_extra_column", column, len(copy.frame), "not loaded; kept in the raw file")
    return StrategyOutcome(recovered=len(copy.frame), note=f"ignored {', '.join(extra)}")


@strategy("add_null_column", 1)
def add_null_column(copy: WorkingCopy, incident: Incident, policy: dict[str, Any]) -> StrategyOutcome:
    for column in incident.columns:
        if copy.contract.columns[column].required:
            raise UnsafeRecovery(f"{column} is required")
        copy.frame[column] = None
        copy.record(incident, "add_null_column", column, len(copy.frame), "optional column loaded as null")
    return StrategyOutcome(recovered=len(copy.frame), note="optional column loaded as null")


@strategy("normalise_values", 3, reveals=True)
def normalise_values(copy: WorkingCopy, incident: Incident, policy: dict[str, Any]) -> StrategyOutcome:
    """Convert values that have exactly one lossless reading; quarantine the rest."""
    converted, failed = 0, 0
    row_level = [f for f in incident.findings if f.rows is not None and f.column in copy.frame.columns]
    for column in sorted({f.column for f in row_level}):
        rows = np.unique(np.concatenate([f.rows for f in row_level if f.column == column]))
        rows = copy.frame.index.intersection(rows)
        spec = copy.contract.columns[column]
        values = copy.frame.loc[rows, column]
        mapping = {v: normalise_value(v, spec) for v in values.dropna().unique()}
        new = values.map(mapping)
        good = new[new.notna()]
        bad = new[new.isna()].index.to_numpy()
        failed += len(bad)
        if failed / copy.received > policy.get("max_quarantine_ratio", 0.0):
            raise UnsafeRecovery(f"{failed} values in {column} have no lossless conversion")
        converted += copy.replace_values(column, good, incident)
        if len(good):
            copy.record(incident, "normalise_values", column, len(good), "converted to the contract format")
        copy.remove(bad, incident, f"{column}: no lossless conversion", "QUARANTINED")
    return StrategyOutcome(converted, failed, f"converted {converted}, quarantined {failed}")


@strategy("quarantine_records", 4)
def quarantine_records(copy: WorkingCopy, incident: Incident, policy: dict[str, Any]) -> StrategyOutcome:
    rows = incident.row_numbers()
    reason = f"{incident.root_cause}: {', '.join(incident.columns) or 'row'}"
    count = copy.remove(rows, incident, reason, "QUARANTINED")
    for number in [r for r in rows if int(r) in copy.corrupt]:
        copy.set_aside.append(SetAside(int(number), copy.corrupt_reasons[int(number)], "QUARANTINED",
                                       json.dumps({"raw_text": copy.corrupt.pop(int(number))}), incident.incident_id))
        count += 1
    copy.record(incident, "quarantine_records", None, count, reason)
    return StrategyOutcome(0, count, f"quarantined {count}")


@strategy("keep_first_version", 4)
def keep_first_version(copy: WorkingCopy, incident: Incident, policy: dict[str, Any]) -> StrategyOutcome:
    """Keep the first of several conflicting versions. Lossy: used for comparison only."""
    rows = copy.frame.index.intersection(incident.row_numbers())
    keys = copy.frame.loc[rows, copy.contract.primary_key]
    later = keys[keys.duplicated(keep="first")].index.to_numpy()
    count = copy.remove(later, incident, "later version of a conflicting key", "QUARANTINED")
    copy.record(incident, "keep_first_version", copy.contract.primary_key, count, "kept first version")
    return StrategyOutcome(len(rows) - count, count, f"kept first version, quarantined {count}")


@strategy("deduplicate", 5)
def deduplicate(copy: WorkingCopy, incident: Incident, policy: dict[str, Any]) -> StrategyOutcome:
    count = copy.remove(incident.row_numbers(), incident, "exact copy", "DUPLICATE_REMOVED")
    copy.record(incident, "deduplicate", copy.contract.primary_key, count, "removed exact copies, kept first")
    return StrategyOutcome(0, 0, f"removed {count} exact copies")


def _impute(copy: WorkingCopy, incident: Incident, name: str, choose: Callable[[str], Any]) -> StrategyOutcome:
    filled = 0
    for column in incident.columns:
        if copy.contract.columns[column].required:
            raise UnsafeRecovery(f"{column} is required and must not be imputed")
        value = choose(column)
        if value is None:
            raise UnsafeRecovery(f"no imputation value configured for {column}")
        empty = copy.frame.index[copy.frame[column].isna()]
        filled += copy.replace_values(column, pd.Series(value, index=empty, dtype=object), incident)
        copy.record(incident, name, column, len(empty), f"null -> {value}")
    return StrategyOutcome(filled, 0, f"filled {filled} optional values")


@strategy("impute_placeholder", 6)
def impute_placeholder(copy: WorkingCopy, incident: Incident, policy: dict[str, Any]) -> StrategyOutcome:
    """Fill with an explicit placeholder, so imputed values cannot pass for real ones."""
    return _impute(copy, incident, "impute_placeholder", lambda c: copy.contract.columns[c].impute)


@strategy("impute_mode", 6)
def impute_mode(copy: WorkingCopy, incident: Incident, policy: dict[str, Any]) -> StrategyOutcome:
    """Fill with the most frequent value. Used for comparison only: it invents facts."""

    def most_frequent(column: str) -> Any:
        mode = copy.frame[column].mode()
        return mode.iloc[0] if len(mode) else None

    return _impute(copy, incident, "impute_mode", most_frequent)
