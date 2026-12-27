from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from selfheal.config import load_config
from selfheal.generation import generate_clean_batch, serialise, write_text
from selfheal.pipeline import Pipeline
from selfheal.validation import ValidationContext


@pytest.fixture(scope="session")
def config():
    # Short backoff keeps the retry tests fast; the retry count is unchanged.
    return load_config().with_overrides(settings={"processing": {"backoff_base_seconds": 0.001}})


@pytest.fixture
def pipeline(tmp_path, config):
    with Pipeline(tmp_path / "ws", config) as p:
        yield p


@pytest.fixture
def clean():
    """200 clean rows as text."""
    return generate_clean_batch(5, 1, 200, jitter=False)


@pytest.fixture
def deliver(tmp_path):
    """Write a frame or raw text as an incoming file and return its path."""

    def _deliver(data, name="batch.csv"):
        if isinstance(data, pd.DataFrame):
            data = serialise(data, "csv" if name.endswith(".csv") else "jsonl")
        return write_text(tmp_path / "in" / name, data)

    return _deliver


@pytest.fixture
def context(config):
    return lambda frame: ValidationContext(frame.where(frame.notna(), None), config.contract)


def by_code(findings):
    return {f.code: f for f in findings}


def rows_of(finding):
    return sorted(np.asarray(finding.rows).tolist())
