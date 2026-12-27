"""Strict type parsing, and the lossless conversions used during recovery."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import ColumnSpec

_INTEGER = re.compile(r"^[+-]?\d{1,15}(?:\.0+)?$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONEY = re.compile(r"^\s*(?:USD|US\$|\$)?\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(?:USD)?\s*$")


@dataclass
class Coerced:
    """Typed values with masks for nulls and unparseable values."""

    values: pd.Series
    null: pd.Series
    bad: pd.Series

    @property
    def valid(self) -> pd.Series:
        return ~(self.null | self.bad)


def coerce(series: pd.Series, spec: ColumnSpec) -> Coerced:
    """Parse text values strictly. Nothing is guessed or repaired here."""
    null = series.isna()
    text = series.where(~null, None)
    if spec.type == "string":
        return Coerced(text, null, pd.Series(False, index=series.index))
    if spec.type == "date":
        looks_iso = text.str.match(_ISO_DATE, na=False).astype(bool)
        parsed = pd.to_datetime(text.where(looks_iso), format="%Y-%m-%d", errors="coerce")
        good = parsed.notna()
        return Coerced(text.where(good, None), null, ~good & ~null)
    numbers = pd.to_numeric(text, errors="coerce").astype(float)
    good = pd.Series(np.isfinite(numbers.to_numpy()), index=series.index)
    if spec.type == "integer":
        good &= text.str.match(_INTEGER, na=False).astype(bool)
    return Coerced(numbers.where(good), null, ~good & ~null)


def normalise_value(value: str, spec: ColumnSpec) -> str | None:
    """Convert one value to its canonical form, or return None if that is not lossless."""
    if spec.type in ("integer", "float"):
        match = _MONEY.match(value)
        return match.group(1).replace(",", "") if match else None
    if spec.type == "date":
        candidates = set()
        for fmt in spec.accepted_formats:
            parsed = pd.to_datetime(value.strip(), format=fmt, errors="coerce")
            if not pd.isna(parsed):
                candidates.add(parsed.strftime("%Y-%m-%d"))
        return candidates.pop() if len(candidates) == 1 else None
    if spec.allowed:
        key = re.sub(r"[\s\-]+", "_", value.strip().lower())
        key = spec.synonyms.get(key, key)
        return key if key in spec.allowed else None
    return None


def typed_frame(frame: pd.DataFrame, columns: dict[str, ColumnSpec]) -> pd.DataFrame:
    """Return a frame with parsed values for every contract column present."""
    return pd.DataFrame(
        {n: coerce(frame[n], s).values for n, s in columns.items() if n in frame.columns},
        index=frame.index,
    )
