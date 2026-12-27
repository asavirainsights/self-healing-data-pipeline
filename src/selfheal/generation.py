"""Reproducible synthetic retail transactions.

Clean batches deliberately contain natural variation (row count, price level,
category mix and a small share of missing optional values), so that the anomaly
detectors have a realistic chance of raising false alarms.
"""

from __future__ import annotations

import io
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

PAYMENTS = ["card", "cash", "bank_transfer", "mobile_wallet"]
REGIONS = ["north", "south", "east", "west"]
SEGMENTS = ["consumer", "business", "student"]
FIRST_DAY = date(2026, 1, 1)


def generate_clean_batch(
    seed: int, batch_no: int, size: int, *, jitter: bool = True, id_offset: int = 0
) -> pd.DataFrame:
    """Generate one clean batch as text values. Same arguments, same data."""
    rng = np.random.default_rng([seed, batch_no, id_offset])
    n = max(1, int(round(size * (1 + (np.clip(rng.normal(0, 0.03), -0.09, 0.09) if jitter else 0)))))
    level = 1 + (rng.normal(0, 0.01) if jitter else 0)
    pay_p = rng.dirichlet(np.array([0.50, 0.20, 0.15, 0.15]) * 800)
    region_p = rng.dirichlet(np.array([0.30, 0.25, 0.25, 0.20]) * 800)
    segment_p = rng.dirichlet(np.array([0.60, 0.25, 0.15]) * 800)
    day = (FIRST_DAY + timedelta(days=batch_no % 365)).isoformat()
    amount = np.clip(rng.lognormal(3.5, 0.8, n) * level, 0.5, 9000)
    segment = rng.choice(SEGMENTS, n, p=segment_p).astype(object)
    segment[rng.random(n) < 0.02] = None
    prefix = f"T{seed % 10000:04d}{batch_no % 10000:04d}"
    return pd.DataFrame(
        {
            "transaction_id": [f"{prefix}{i:07d}" for i in range(id_offset, id_offset + n)],
            "customer_id": [f"C{c:06d}" for c in rng.integers(1, 50_000, n)],
            "transaction_date": day,
            "amount": [f"{a:.2f}" for a in amount],
            "quantity": [str(q) for q in np.minimum(1 + rng.poisson(1.5, n), 100)],
            "payment_method": rng.choice(PAYMENTS, n, p=pay_p),
            "store_region": rng.choice(REGIONS, n, p=region_p),
            "customer_segment": segment,
        }
    )


def serialise(frame: pd.DataFrame, file_format: str = "csv") -> str:
    """Serialise a text frame to CSV or JSON Lines."""
    if file_format == "csv":
        buffer = io.StringIO()
        frame.to_csv(buffer, index=False, lineterminator="\n")
        return buffer.getvalue()
    if file_format == "jsonl":
        records = frame.astype(object).where(frame.notna(), None).to_dict("records")
        return "".join(json.dumps(r) + "\n" for r in records)
    raise ValueError(f"unsupported format: {file_format}")


def write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8", errors="surrogateescape"))
    return path
