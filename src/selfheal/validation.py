"""Rule-based validation.

Rules are functions registered by name. `rules_from_contract` turns column
attributes into rule specifications, so adding a column or a constraint is a
configuration change. A new kind of rule is one decorated function.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd

from .coercion import Coerced, coerce
from .config import Contract
from .models import Finding


@dataclass(frozen=True)
class RuleSpec:
    rule: str
    columns: tuple[str, ...]
    params: dict[str, Any] = field(default_factory=dict)


class ValidationContext:
    """Parsed view of a batch. Absent contract columns appear as all-null."""

    def __init__(self, frame: pd.DataFrame, contract: Contract) -> None:
        self.frame = frame
        self.contract = contract
        self.coerced: dict[str, Coerced] = {}
        for name, spec in contract.columns.items():
            series = frame[name] if name in frame.columns else pd.Series(None, index=frame.index, dtype=object)
            self.coerced[name] = coerce(series, spec)


RuleFunction = Callable[[ValidationContext, RuleSpec], tuple[str, pd.Series, str]]
REGISTRY: dict[str, RuleFunction] = {}


def rule(name: str) -> Callable[[RuleFunction], RuleFunction]:
    def register(func: RuleFunction) -> RuleFunction:
        REGISTRY[name] = func
        return func

    return register


@rule("not_null")
def _not_null(ctx: ValidationContext, spec: RuleSpec) -> tuple[str, pd.Series, str]:
    return "quality.null_required", ctx.coerced[spec.columns[0]].null, "required value is missing"


@rule("type")
def _type(ctx: ValidationContext, spec: RuleSpec) -> tuple[str, pd.Series, str]:
    column = spec.columns[0]
    expected = ctx.contract.columns[column].type
    code = "quality.date_invalid" if expected == "date" else "quality.type_invalid"
    return code, ctx.coerced[column].bad, f"value is not a valid {expected}"


@rule("pattern")
def _pattern(ctx: ValidationContext, spec: RuleSpec) -> tuple[str, pd.Series, str]:
    parsed = ctx.coerced[spec.columns[0]]
    matches = parsed.values.astype("object").str.match(spec.params["regex"], na=False).astype(bool)
    return "quality.type_invalid", parsed.valid & ~matches, "value does not match the required format"


@rule("range")
def _range(ctx: ValidationContext, spec: RuleSpec) -> tuple[str, pd.Series, str]:
    parsed, low, high = ctx.coerced[spec.columns[0]], spec.params.get("min"), spec.params.get("max")
    values, outside = parsed.values[parsed.valid], pd.Series(False, index=parsed.values.index)
    failed = pd.Series(False, index=values.index)
    if low is not None:
        failed |= values < low
    if high is not None:
        failed |= values > high
    outside.loc[values.index] = failed.astype(bool)
    return "quality.range", outside, f"value is outside [{low}, {high}]"


@rule("allowed")
def _allowed(ctx: ValidationContext, spec: RuleSpec) -> tuple[str, pd.Series, str]:
    parsed = ctx.coerced[spec.columns[0]]
    return "quality.category", parsed.valid & ~parsed.values.isin(spec.params["values"]), "value is not an allowed category"


@rule("product_max")
def _product_max(ctx: ValidationContext, spec: RuleSpec) -> tuple[str, pd.Series, str]:
    left, right = (ctx.coerced[c] for c in spec.columns)
    both = left.valid & right.valid
    product = left.values.where(both).astype(float) * right.values.where(both).astype(float)
    return "quality.range", (product > spec.params["max"]) & both, f"product exceeds {spec.params['max']}"


def rules_from_contract(contract: Contract) -> list[RuleSpec]:
    """Derive the rule list from the column attributes in the contract."""
    rules: list[RuleSpec] = []
    for name, col in contract.columns.items():
        if col.required:
            rules.append(RuleSpec("not_null", (name,)))
        if col.type != "string":
            rules.append(RuleSpec("type", (name,)))
        if col.pattern:
            rules.append(RuleSpec("pattern", (name,), {"regex": col.pattern}))
        if col.min is not None or col.max is not None:
            rules.append(RuleSpec("range", (name,), {"min": col.min, "max": col.max}))
        if col.allowed:
            rules.append(RuleSpec("allowed", (name,), {"values": list(col.allowed)}))
    for extra in contract.extra_rules:
        params = {k: v for k, v in extra.items() if k not in ("rule", "columns")}
        rules.append(RuleSpec(extra["rule"], tuple(extra["columns"]), params))
    unknown = {r.rule for r in rules} - set(REGISTRY)
    if unknown:
        raise ValueError(f"unknown validation rules: {sorted(unknown)}")
    return rules


def row_finding(code: str, mask: pd.Series, message: str, column: str | None, samples: pd.Series | None = None) -> Finding | None:
    """Build a finding from a row mask, or None when no row is affected."""
    count = int(mask.sum())
    if not count:
        return None
    details: dict[str, Any] = {}
    if samples is not None:
        details["samples"] = [str(v) for v in samples[mask].drop_duplicates().head(3)]
    label = f"{column}: " if column else ""
    return Finding(code, f"{label}{message} ({count} rows)", column, count, count / len(mask),
                   rows=mask.index.to_numpy()[mask.to_numpy()], details=details)


def validate_rows(ctx: ValidationContext, rules: list[RuleSpec]) -> list[Finding]:
    """Evaluate every rule and return one finding per violated rule."""
    findings = []
    for spec in rules:
        code, mask, message = REGISTRY[spec.rule](ctx, spec)
        column = spec.columns[0]
        samples = ctx.frame[column] if column in ctx.frame.columns else None
        found = row_finding(code, mask, message, column, samples)
        if found:
            findings.append(found)
    return findings


def find_duplicates(
    ctx: ValidationContext, existing: pd.DataFrame | None = None, invalid_rows: np.ndarray | None = None
) -> list[Finding]:
    """Separate exact copies (safe to drop) from conflicting versions (not safe).

    `existing` holds rows other batches already loaded under the same keys.
    Rows in `invalid_rows` already break another rule. They will be repaired or
    quarantined for that reason, so they do not compete with a valid version.
    """
    pk = ctx.contract.primary_key
    present = [c for c in ctx.contract.column_names if c in ctx.frame.columns]
    if pk not in present or ctx.frame.empty:
        return []
    key = ctx.frame[pk]
    typed = pd.DataFrame({c: ctx.coerced[c].values.where(ctx.coerced[c].valid, ctx.frame[c]) for c in present})
    copy = typed.duplicated(keep="first") & key.notna()
    usable = key.notna()
    if invalid_rows is not None and len(invalid_rows):
        usable &= ~key.index.isin(invalid_rows)
    distinct = key[~copy & usable]
    conflict_keys = distinct[distinct.duplicated(keep=False)].unique()
    conflict = key.isin(conflict_keys) & usable
    exact = copy & ~conflict

    replayed = pd.Series(False, index=ctx.frame.index)
    if existing is not None and not existing.empty:
        compare = [c for c in present if ctx.contract.columns[c].required]
        old = existing.drop_duplicates(pk).set_index(pk)
        candidates = key.isin(old.index) & usable & ~conflict & ~exact
        aligned = old.reindex(key[candidates])
        same = np.ones(int(candidates.sum()), dtype=bool)
        for column in compare:
            if column == pk:
                continue
            mine, theirs = typed.loc[candidates, column], aligned[column]
            if ctx.contract.columns[column].type in ("integer", "float"):
                mine = pd.to_numeric(mine, errors="coerce")
                same &= np.isclose(mine.to_numpy(float), theirs.to_numpy(float), equal_nan=False)
            else:
                same &= mine.to_numpy() == theirs.to_numpy()
        replayed.loc[candidates] = same
        conflict.loc[candidates] = ~same
    found = [
        row_finding("quality.duplicate_exact", exact, "exact copy of an earlier row", pk),
        row_finding("quality.duplicate_replayed", replayed, "row was already loaded by an earlier batch", pk),
        row_finding("quality.duplicate_conflict", conflict, "same key with different values", pk, key),
    ]
    return [f for f in found if f]
