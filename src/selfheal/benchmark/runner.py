"""Run the experiments, store raw rows and produce the report."""

from __future__ import annotations

import json
import platform
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
import psutil

from ..config import CONFIG_DIR, PROJECT_ROOT, load_config, read_yaml
from ..models import utc_now
from . import experiments as x
from .report import summarise, write_charts, write_tables

RAW_FILES = {"a": "a_clean.csv", "bc": "bc_cases.csv", "incidents": "bc_incidents.csv", "d": "d_scalability.csv",
             "e_strategies": "e_strategies.csv", "e_retries": "e_retries.csv"}


def environment() -> dict[str, object]:
    return {
        "recorded_at": utc_now(), "python": sys.version.split()[0], "platform": platform.platform(),
        "processor": platform.processor(), "logical_cpus": psutil.cpu_count(),
        "ram_gb": round(psutil.virtual_memory().total / 2**30, 1),
        "ram_available_gb": round(psutil.virtual_memory().available / 2**30, 1),
        "pandas": pd.__version__, "numpy": np.__version__, "sqlite": sqlite3.sqlite_version,
    }


def run_benchmark(profile: str = "full", output: Path = PROJECT_ROOT / "results", echo: Callable[[str], None] = print) -> dict:
    """Run every experiment of a profile and write all result files."""
    params, config = read_yaml(CONFIG_DIR / "experiments.yaml")[profile], load_config()
    raw, work = output / "raw", PROJECT_ROOT / "runtime" / "benchmark"
    env, seconds, data = environment(), {}, {}

    rows, seconds["A"] = x.timed(lambda: x.experiment_a(config, params["a"], work, echo))
    data["a"] = x.save(rows, raw / RAW_FILES["a"])
    (cases, incidents), seconds["B_C"] = x.timed(lambda: x.experiments_b_c(config, params, work, echo))
    data["bc"] = x.save(cases, raw / RAW_FILES["bc"])
    data["incidents"] = x.save(incidents, raw / RAW_FILES["incidents"])
    rows, seconds["D"] = x.timed(lambda: x.experiment_d(params["d"], work, echo))
    data["d"] = x.save(rows, raw / RAW_FILES["d"])
    (rows, retries), seconds["E"] = x.timed(lambda: x.experiment_e(config, params, work, echo))
    data["e_strategies"] = x.save(rows, raw / RAW_FILES["e_strategies"])
    data["e_retries"] = x.save(retries, raw / RAW_FILES["e_retries"])
    shutil.rmtree(work, ignore_errors=True)

    snapshot = output / "config_used"
    snapshot.mkdir(parents=True, exist_ok=True)
    for source in CONFIG_DIR.glob("*.yaml"):
        shutil.copy(source, snapshot / source.name)
    meta = {"profile": profile, "parameters": params, "environment": env, "experiment_seconds": seconds}
    (output / "run_info.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return build_report(output)


def build_report(output: Path = PROJECT_ROOT / "results") -> dict:
    """Recompute the summary, tables and charts from stored raw rows."""
    raw = {name: pd.read_csv(output / "raw" / file) for name, file in RAW_FILES.items()}
    summary = summarise(raw)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    write_tables(summary, output / "tables.md")
    write_charts(summary, output / "charts")
    return summary
