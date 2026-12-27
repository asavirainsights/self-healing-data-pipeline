"""Explainable statistical checks against a moving window of accepted batches.

Each check reports the observed value, the baseline and the z-score or distance
that triggered it. Standard deviations have floors, because a handful of very
similar batches would otherwise make harmless variation look extreme.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .models import Finding
from .validation import ValidationContext


def build_profile(
    ctx: ValidationContext, received: int, duplicate_rows: int, outlier_multiplier: float = 3.0
) -> dict[str, Any]:
    """Summarise a batch. Statistics use contract-valid values only."""
    n = max(len(ctx.frame), 1)
    profile: dict[str, Any] = {
        "row_count": received,
        "duplicate_ratio": duplicate_rows / n,
        "missing": {c: float(p.null.mean()) if len(p.null) else 0.0 for c, p in ctx.coerced.items()},
        "numeric": {},
        "categories": {},
    }
    for name, spec in ctx.contract.columns.items():
        parsed = ctx.coerced[name]
        values = parsed.values[parsed.valid]
        if spec.type in ("integer", "float"):
            if spec.min is not None:
                values = values[values >= spec.min]
            if spec.max is not None:
                values = values[values <= spec.max]
            if len(values):
                q1, median, q3 = np.percentile(values.to_numpy(float), [25, 50, 75])
                spread = outlier_multiplier * (q3 - q1)
                outside = (values < q1 - spread) | (values > q3 + spread)
                profile["numeric"][name] = {
                    "q1": float(q1), "median": float(median), "q3": float(q3), "iqr": float(q3 - q1),
                    "mean": float(values.mean()), "outlier_share": float(outside.mean()),
                }
        elif spec.allowed:
            shares = values[values.isin(spec.allowed)].value_counts(normalize=True)
            profile["categories"][name] = {str(k): float(v) for k, v in shares.items()}
    return profile


def z_score(value: float, history: list[float], floor: float) -> tuple[float, float, float]:
    """Return (z, moving average, standard deviation used)."""
    mean = float(np.mean(history))
    std = max(float(np.std(history, ddof=1)) if len(history) > 1 else 0.0, floor, 1e-12)
    return (value - mean) / std, mean, std


def _finding(code: str, message: str, z: float, threshold: float, column: str | None = None, /, **details: Any) -> Finding:
    # Strength is 0.5 at the alert threshold and saturates at twice the threshold.
    return Finding(code, message, column, strength=min(1.0, abs(z) / (2 * threshold)),
                   details={k: round(v, 4) if isinstance(v, float) else v for k, v in details.items()})


def detect_anomalies(
    ctx: ValidationContext, profile: dict[str, Any], history: list[dict[str, Any]],
    settings: dict[str, Any], duplicate_rows: int,
) -> list[Finding]:
    """Compare a batch profile with recent accepted batches."""
    if len(history) < settings["min_history"]:
        return []
    limit = settings["z_threshold"]
    found: list[Finding] = []

    counts = [h["row_count"] for h in history]
    floor = settings["volume_std_floor"] * float(np.mean(counts))
    z, mean, std = z_score(profile["row_count"], counts, floor)
    if abs(z) >= limit:
        direction = "low" if z < 0 else "high"
        without_copies = (profile["row_count"] - duplicate_rows - mean) / std
        due_to_copies = direction == "high" and duplicate_rows > 0 and without_copies < limit
        code = "anomaly.volume_from_duplicates" if due_to_copies else f"anomaly.volume_{direction}"
        item = _finding(code, f"{profile['row_count']} records against a moving average of {mean:.0f}", z, limit,
                              observed=profile["row_count"], baseline=mean, z=z,
                              change=profile["row_count"] / mean - 1)
        item.affected = round(abs(profile["row_count"] - mean))
        found.append(item)

    z, mean, _ = z_score(profile["duplicate_ratio"], [h["duplicate_ratio"] for h in history], settings["duplicate_std_floor"])
    if z >= limit and profile["duplicate_ratio"] - mean >= settings["duplicate_min_delta"]:
        found.append(_finding("anomaly.duplicate_rate", f"duplicate share {profile['duplicate_ratio']:.1%}, usually {mean:.1%}",
                              z, limit, ctx.contract.primary_key, observed=profile["duplicate_ratio"], baseline=mean, z=z))

    for column, share in profile["missing"].items():
        z, mean, _ = z_score(share, [h["missing"].get(column, 0.0) for h in history], settings["missing_std_floor"])
        if z >= limit and share - mean >= settings["missing_min_delta"]:
            required = ctx.contract.columns[column].required
            item = _finding("anomaly.missing_required_rate" if required else "anomaly.missing_optional_rate",
                            f"{column}: {share:.1%} missing, usually {mean:.1%}", z, limit, column,
                            observed=share, baseline=mean, z=z)
            mask = ctx.coerced[column].null
            item.rows, item.affected, item.ratio = mask.index.to_numpy()[mask.to_numpy()], int(mask.sum()), share
            found.append(item)

    for column, stats in profile["numeric"].items():
        past = [h["numeric"][column] for h in history if column in h["numeric"]]
        if len(past) < settings["min_history"]:
            continue
        for metric, rel in (("median", settings["median_std_floor"]), ("iqr", settings["iqr_std_floor"])):
            series = [p[metric] for p in past]
            z, mean, _ = z_score(stats[metric], series, rel * abs(float(np.mean(series))))
            if abs(z) >= limit:
                found.append(_finding("anomaly.numeric_shift", f"{column}: {metric} {stats[metric]:.2f}, usually {mean:.2f}",
                                      z, limit, column, metric=metric, observed=stats[metric], baseline=mean, z=z))
        found.extend(_outlier_share(ctx, column, past, settings))

    for column, shares in profile["categories"].items():
        past = [h["categories"].get(column, {}) for h in history]
        names = set(shares).union(*past)
        average = {k: float(np.mean([p.get(k, 0.0) for p in past])) for k in names}
        distance = 0.5 * sum(abs(shares.get(k, 0.0) - average[k]) for k in names)
        threshold = settings["category_tvd_threshold"]
        if shares and distance >= threshold:
            found.append(_finding("anomaly.category_shift", f"{column}: category mix moved by {distance:.1%} (total variation)",
                                  distance, threshold, column, distance=distance, threshold=threshold))
    for item in found:
        if item.code in ("anomaly.numeric_shift", "anomaly.outlier_share", "anomaly.category_shift"):
            item.affected, item.ratio = len(ctx.frame), 1.0   # a shift concerns the whole batch
    return found


def _outlier_share(ctx: ValidationContext, column: str, past: list[dict[str, float]], settings: dict[str, Any]) -> list[Finding]:
    """Share of values beyond Tukey fences built from historical quartiles."""
    q1, q3 = (float(np.mean([p[k] for p in past])) for k in ("q1", "q3"))
    spread = settings["outlier_iqr_multiplier"] * (q3 - q1)
    parsed, spec = ctx.coerced[column], ctx.contract.columns[column]
    values = parsed.values[parsed.valid].astype(float)
    if spec.min is not None:
        values = values[values >= spec.min]
    if spec.max is not None:
        values = values[values <= spec.max]
    share = float(((values < q1 - spread) | (values > q3 + spread)).mean()) if len(values) else 0.0
    usual = float(np.mean([p["outlier_share"] for p in past]))
    excess = share - usual
    if excess < settings["outlier_min_delta"]:
        return []
    return [_finding("anomaly.outlier_share", f"{column}: {share:.1%} of values beyond the IQR fences, usually {usual:.1%}",
                     excess, settings["outlier_min_delta"], column, observed=share, baseline=usual)]
