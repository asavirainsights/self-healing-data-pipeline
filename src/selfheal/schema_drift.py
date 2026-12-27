"""Compare an incoming schema with the contract baseline."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

import pandas as pd

from .coercion import coerce
from .config import ColumnSpec
from .models import Finding, Severity
from .validation import ValidationContext


@dataclass
class SchemaDifference:
    kind: str
    column: str
    severity: str
    breaking: bool
    detail: str


def infer_type(series: pd.Series, sample: int = 1000) -> str:
    """Infer the logical type that at least 95% of sampled values satisfy."""
    values = series.dropna().head(sample)
    if values.empty:
        return "unknown"
    for candidate in ("integer", "float", "date"):
        if (~coerce(values, ColumnSpec("x", candidate)).bad).mean() >= 0.95:
            return candidate
    return "string"


def observed_schema(frame: pd.DataFrame) -> dict[str, str]:
    return {str(c): infer_type(frame[c]) for c in frame.columns}


def rename_similarity(missing: ColumnSpec, name: str, values: pd.Series) -> float:
    """Average of name similarity and the share of values that fit the contract."""
    lowered = name.strip().lower()
    aliases = {a.lower() for a in missing.aliases}
    by_name = 1.0 if lowered in aliases or lowered == missing.name else SequenceMatcher(None, missing.name, lowered).ratio()
    sample = values.dropna().head(1000)
    if sample.empty:
        return 0.0
    parsed = coerce(sample, missing)
    fits = parsed.valid
    if missing.pattern:
        fits &= sample.str.match(missing.pattern, na=False).astype(bool)
    if missing.allowed:
        fits &= sample.isin(missing.allowed)
    return 0.5 * by_name + 0.5 * float(fits.mean())


def compare_schema(ctx: ValidationContext, settings: dict[str, Any]) -> tuple[list[Finding], list[SchemaDifference]]:
    """Return schema symptoms plus a graded difference list for the audit trail."""
    frame, contract = ctx.frame, ctx.contract
    findings: list[Finding] = []
    differences: list[SchemaDifference] = []
    missing = [c for c in contract.column_names if c not in frame.columns]
    added = [str(c) for c in frame.columns if c not in contract.columns]

    renamed_from: dict[str, str] = {}
    for column in missing:
        scores = {a: rename_similarity(contract.columns[column], a, frame[a]) for a in added if a not in renamed_from.values()}
        if scores:
            best = max(scores, key=scores.get)
            if scores[best] >= settings["rename_similarity"]:
                renamed_from[column] = best
                known = best.strip().lower() in {a.lower() for a in contract.columns[column].aliases}
                findings.append(Finding(
                    "schema.rename_candidate", f"{column} appears to have been renamed to {best}", column,
                    len(frame), 1.0, strength=scores[best],
                    details={"new_name": best, "similarity": round(scores[best], 3), "known_alias": known}))
                differences.append(SchemaDifference("renamed", column, Severity.HIGH, True, f"now called {best}"))
    for column in missing:
        required = contract.columns[column].required
        code = "schema.missing_required" if required else "schema.missing_optional"
        findings.append(Finding(code, f"column {column} is absent", column, len(frame), 1.0))
        if column not in renamed_from:
            severity = Severity.CRITICAL if required else Severity.MEDIUM
            differences.append(SchemaDifference("removed", column, severity, required, "column is absent"))
    for column in added:
        old = next((k for k, v in renamed_from.items() if v == column), None)
        findings.append(Finding("schema.column_added", f"unexpected column {column}", old or column,
                                len(frame), 1.0, details={"name": column}))
        if old is None:
            differences.append(SchemaDifference("added", column, Severity.LOW, False, "not in the contract"))
    for column, spec in contract.columns.items():
        if column not in frame.columns:
            continue
        parsed = ctx.coerced[column]
        populated = int((~parsed.null).sum())
        bad = int(parsed.bad.sum()) / populated if populated else 0.0
        if bad >= settings["type_change_ratio"]:
            now = infer_type(frame[column])
            code = "schema.date_format_changed" if spec.type == "date" else "schema.type_changed"
            findings.append(Finding(code, f"{column}: {bad:.0%} of values are not {spec.type} (looks like {now})",
                                    column, int(parsed.bad.sum()), bad, details={"expected": spec.type, "observed": now}))
            differences.append(SchemaDifference("type_changed", column, Severity.HIGH, True, f"{spec.type} -> {now}"))
    return findings, differences
