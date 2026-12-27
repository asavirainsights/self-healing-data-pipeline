"""Controlled, reproducible failure injection.

An injector changes a clean batch, its serialised text, or the behaviour of the
loader. Injectors know nothing about the detectors. The clean batch is returned
too, as ground truth for the evaluation.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from .config import CONFIG_DIR, read_yaml
from .generation import generate_clean_batch, serialise
from .loader import NoFaults, TransientProcessingError


@dataclass(frozen=True)
class Variant:
    """One configured form of a scenario."""

    scenario_id: str
    name: str
    title: str
    category: str
    injector: str
    params: dict[str, Any]
    expected_causes: tuple[str, ...]
    expected_status: str

    @property
    def key(self) -> str:
        return f"{self.scenario_id}/{self.name}"


def load_scenarios(path: Path = CONFIG_DIR / "scenarios.yaml") -> dict[str, Variant]:
    """Read every scenario variant, keyed as 'S04/exact_10pct'."""
    variants = {}
    for sid, spec in read_yaml(path)["scenarios"].items():
        for name, raw in spec["variants"].items():
            params = dict(raw)
            causes = params.pop("expected_causes", spec.get("expected_causes"))
            status = params.pop("expected_status", spec.get("expected_status"))
            variant = Variant(sid, name, spec["name"], spec["category"], spec["injector"], params, tuple(causes), status)
            variants[variant.key] = variant
    return variants


class FaultPlan(NoFaults):
    """Fails a fixed number of load attempts, part-way through or at publish time."""

    def __init__(self, chunk_failures: int = 0, publish_failures: int = 0) -> None:
        self.chunk_failures = chunk_failures
        self.publish_failures = publish_failures

    def before_chunk(self, attempt: int, chunk: int) -> None:
        # Failing on the second chunk leaves committed partial output behind.
        if chunk == 1 and attempt <= self.chunk_failures:
            raise TransientProcessingError("injected: worker lost during chunk 2")

    def before_publish(self, attempt: int) -> None:
        if attempt <= self.publish_failures:
            raise sqlite3.OperationalError("injected: database is locked")


@dataclass
class Draft:
    """A batch while injectors are being applied."""

    frame: pd.DataFrame
    rng: np.random.Generator
    seed: int
    batch_no: int
    affected: int = 0
    text_edits: list[Callable[[list[str]], list[str]]] = field(default_factory=list)
    faults: FaultPlan = field(default_factory=FaultPlan)

    def pick(self, ratio: float, among: np.ndarray | None = None) -> np.ndarray:
        """Choose row positions without replacement."""
        pool = np.arange(len(self.frame)) if among is None else among
        count = min(len(pool), max(1, int(round(ratio * len(self.frame)))))
        return np.sort(self.rng.choice(pool, count, replace=False))

    def set_values(self, column: str, rows: np.ndarray, values: Any) -> None:
        self.frame.iloc[rows, self.frame.columns.get_loc(column)] = values
        self.affected += len(rows)


@dataclass
class InjectedBatch:
    variant: Variant | None
    text: str
    truth: pd.DataFrame
    affected: int
    hooks: NoFaults


INJECTORS: dict[str, Callable[..., None]] = {}


def injector(func: Callable[..., None]) -> Callable[..., None]:
    INJECTORS[func.__name__] = func
    return func


@injector
def drop_column(d: Draft, column: str) -> None:
    d.frame = d.frame.drop(columns=column)
    d.affected += len(d.frame)


@injector
def add_column(d: Draft, column: str, value: str) -> None:
    d.frame[column] = value
    d.affected += len(d.frame)


@injector
def rename_column(d: Draft, column: str, to: str) -> None:
    d.frame = d.frame.rename(columns={column: to})
    d.affected += len(d.frame)


@injector
def wrong_type(d: Draft, column: str, style: str, ratio: float) -> None:
    rows = d.pick(ratio)
    if style == "currency":
        values = [f"USD {float(v):,.2f}" for v in d.frame[column].iloc[rows]]
        d.frame[column] = d.frame[column].astype(object)
    else:
        values = [f"err#{i % 7}" for i in rows]
    d.set_values(column, rows, values)


@injector
def duplicate_rows(d: Draft, ratio: float) -> None:
    rows = d.pick(ratio)
    combined = pd.concat([d.frame, d.frame.iloc[rows]], ignore_index=True)
    d.frame = combined.iloc[d.rng.permutation(len(combined))].reset_index(drop=True)
    d.affected += len(rows)


@injector
def conflicting_rows(d: Draft, ratio: float) -> None:
    rows = d.pick(ratio)
    copies = d.frame.iloc[rows].copy()
    copies["amount"] = [f"{float(a) + 10:.2f}" for a in copies["amount"]]
    combined = pd.concat([d.frame, copies], ignore_index=True)
    d.frame = combined.iloc[d.rng.permutation(len(combined))].reset_index(drop=True)
    d.affected += len(rows)


@injector
def blank_values(d: Draft, column: str, ratio: float) -> None:
    d.set_values(column, d.pick(ratio), None)


@injector
def bad_numbers(d: Draft, column: str, ratio: float, value: str) -> None:
    d.set_values(column, d.pick(ratio), value)


@injector
def drop_rows(d: Draft, ratio: float) -> None:
    removed = d.pick(ratio)
    d.frame = d.frame.drop(index=d.frame.index[removed]).reset_index(drop=True)
    d.affected += len(removed)


@injector
def extra_rows(d: Draft, ratio: float) -> None:
    count = int(round(ratio * len(d.frame)))
    extra = generate_clean_batch(d.seed, d.batch_no, count, jitter=False, id_offset=5_000_000)
    d.frame = pd.concat([d.frame, extra], ignore_index=True)
    d.affected += count


@injector
def bad_dates(d: Draft, style: str, ratio: float) -> None:
    rows = d.pick(ratio)
    dates = pd.to_datetime(d.frame["transaction_date"].iloc[rows])
    if style == "impossible":
        values = [f"{t.year}-13-{t.day + 31}" for t in dates]
    else:
        values = [t.strftime(style) for t in dates]
    d.set_values("transaction_date", rows, values)


@injector
def bad_categories(d: Draft, column: str, ratio: float, value: str, only: str | None = None) -> None:
    pool = None if only is None else np.flatnonzero(d.frame[column].to_numpy() == only)
    d.set_values(column, d.pick(ratio, pool), value)


@injector
def scale_values(d: Draft, column: str, factor: float) -> None:
    d.frame[column] = [f"{float(v) * factor:.2f}" for v in d.frame[column]]
    d.affected += len(d.frame)


@injector
def shift_mix(d: Draft, column: str, ratio: float, value: str) -> None:
    """Overwrite a share of rows with one category. Rows that already had it stay correct."""
    rows = d.pick(ratio)
    changed = int((d.frame[column].iloc[rows] != value).sum())
    d.set_values(column, rows, value)
    d.affected += changed - len(rows)


@injector
def corrupt_lines(d: Draft, ratio: float) -> None:
    """Damage lines in four ways: truncation, extra fields, garbage bytes, a stray quote."""
    rows = d.pick(ratio)
    d.affected += len(rows)

    def edit(lines: list[str]) -> list[str]:
        for i, row in enumerate(rows):
            line = lines[row + 1]
            damaged = (line[: len(line) // 2], line + ",x,y", line[:10] + "\x00\x01\udcff" + line[14:], '"' + line)
            lines[row + 1] = damaged[i % 4]
        return lines

    d.text_edits.append(edit)


@injector
def destroy_header(d: Draft) -> None:
    d.affected += len(d.frame)
    d.text_edits.append(lambda lines: ["\x00\x01\x02\udcff\udcfe", *lines[1:]])


@injector
def processing_fault(d: Draft, failures: int) -> None:
    d.faults.chunk_failures = failures
    d.affected += len(d.frame)


@injector
def storage_fault(d: Draft, failures: int) -> None:
    d.faults.publish_failures = failures
    d.affected += len(d.frame)


@injector
def compound(d: Draft, parts: list[dict[str, Any]]) -> None:
    for part in parts:
        params = {k: v for k, v in part.items() if k != "injector"}
        INJECTORS[part["injector"]](d, **params)


def build_batch(variant: Variant | None, seed: int, batch_no: int, size: int) -> InjectedBatch:
    """Generate a clean batch and apply one scenario variant (None keeps it clean)."""
    truth = generate_clean_batch(seed, batch_no, size)
    draft = Draft(truth.copy(), np.random.default_rng([seed, batch_no, 77]), seed, batch_no)
    if variant is not None:
        INJECTORS[variant.injector](draft, **variant.params)
    text = serialise(draft.frame)
    if draft.text_edits:
        lines = text.rstrip("\n").split("\n")
        for edit in draft.text_edits:
            lines = edit(lines)
        text = "\n".join(lines) + "\n"
    return InjectedBatch(variant, text, truth, draft.affected, draft.faults)
