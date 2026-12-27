"""Experiments A to E. Each returns raw per-run rows; nothing is aggregated here."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

import numpy as np
import pandas as pd

from ..config import AppConfig, Contract
from ..database import Database
from ..generation import write_text
from ..injection import FaultPlan, Variant, build_batch, load_scenarios
from ..loader import TransientProcessingError
from ..models import BatchResult
from ..pipeline import DETECT_ONLY, SELF_HEALING, Pipeline
from ..root_cause import largest_symptom_diagnosis
from ..unguarded import UNGUARDED, load_unguarded
from .scoring import score_batch

Progress = Callable[[str], None]


@contextmanager
def scratch(base: Path, name: str) -> Iterator[Path]:
    """A workspace that is empty at the start and removed afterwards."""
    path = base / name
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def output_problems(db: Database, contract: Contract, batch_id: str) -> dict[str, int]:
    """Count contract violations in the output table, for any mode."""
    pk = f'"{contract.primary_key}"'
    required = " OR ".join(f'"{n}" IS NULL' for n, c in contract.columns.items() if c.required)
    invalid: list[str] = []
    for name, spec in contract.columns.items():
        col = f'"{name}"'
        if spec.type in ("integer", "float"):
            invalid.append(f"({col} IS NOT NULL AND (typeof({col})='text' OR {col}<{spec.min} OR {col}>{spec.max}))")
        elif spec.type == "date":
            invalid.append(f"({col} IS NOT NULL AND date({col}) IS NOT {col})")
        elif spec.allowed:
            names = ", ".join(f"'{a}'" for a in spec.allowed)
            invalid.append(f"({col} IS NOT NULL AND {col} NOT IN ({names}))")
    where = "FROM records_processed WHERE batch_id=?"
    return {
        "out_duplicate_keys": db.scalar(f"SELECT COUNT(*)-COUNT(DISTINCT {pk}) {where} AND {pk} IS NOT NULL", (batch_id,)),
        "out_missing_required": db.scalar(f"SELECT COUNT(*) {where} AND ({required})", (batch_id,)),
        "out_invalid": db.scalar(f"SELECT COUNT(*) {where} AND ({' OR '.join(invalid)})", (batch_id,)),
    }


def _case_row(result: BatchResult, variant: Variant | None) -> dict[str, Any]:
    return {
        "scenario": variant.scenario_id if variant else "clean", "variant": variant.key if variant else "clean",
        "category": variant.category if variant else "clean", "batch_id": result.batch_id,
        "expected_causes": "|".join(sorted(variant.expected_causes)) if variant else "",
        "actual_causes": "|".join(sorted(result.causes)),
        "expected_status": variant.expected_status if variant else "COMPLETED", "status": result.status,
        "incidents": len(result.incidents), "received": result.received, "loaded": result.loaded,
        "quarantined": result.quarantined, "duplicates_removed": result.duplicates_removed,
        "checks_failed": sum(not c.passed for c in result.checks), "detection_ms": round(result.detection_ms, 2),
        "recovery_ms": None if result.recovery_ms is None else round(result.recovery_ms, 2),
        "total_ms": round(result.total_ms, 2), "error": result.error or "",
    }


def experiment_a(config: AppConfig, params: dict[str, Any], work: Path, progress: Progress) -> list[dict[str, Any]]:
    """Clean data through the full pipeline and through the unguarded job."""
    rows = []
    for repeat in range(params["repeats"]):
        progress(f"A: repeat {repeat + 1}")
        seed = 200 + repeat
        for mode in (UNGUARDED, SELF_HEALING):
            with scratch(work, f"a_{mode}") as ws, Pipeline(ws, config) as pipe:
                for n in range(params["batches"]):
                    batch = build_batch(None, seed, n, params["batch_size"])
                    path = write_text(ws / "in" / f"{n}.csv", batch.text)
                    result = pipe.process_file(path) if mode == SELF_HEALING else load_unguarded(pipe.db, path, pipe.loader.chunk_size)
                    rows.append({"repeat": repeat, "mode": mode, "batch_no": n, **_case_row(result, None)})
    return rows


def experiments_b_c(
    config: AppConfig, params: dict[str, Any], work: Path, progress: Progress
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The same faulty and clean files through three modes.

    B: `unguarded` (no checks) and `detect_only` (checks, no recovery).
    C: `self_healing`.
    """
    variants = list(load_scenarios().values())
    warm, size = params["warm_up_batches"], params["batch_size"]
    cases, incidents = [], []
    for seed in params["seeds"]:
        order = np.random.default_rng(seed).permutation(len(variants))
        schedule: list[Variant | None] = [None] * warm
        for index in order:                       # every faulty batch is followed by a clean control
            schedule += [variants[index], None]
        for mode in (UNGUARDED, DETECT_ONLY, SELF_HEALING):
            progress(f"B/C: seed {seed}, {mode}")
            pipe_mode = mode if mode != UNGUARDED else SELF_HEALING
            with scratch(work, f"bc_{mode}") as ws, Pipeline(ws, config, pipe_mode) as pipe:
                for number, variant in enumerate(schedule):
                    batch = build_batch(variant, seed, number, size)
                    path = write_text(ws / "in" / f"{number}.csv", batch.text)
                    if mode == UNGUARDED:
                        result = load_unguarded(pipe.db, path, pipe.loader.chunk_size, batch.hooks)
                    else:
                        result = pipe.process_file(path, batch.hooks)
                    if number < warm:
                        continue
                    row = {"seed": seed, "mode": mode, "batch_no": number, **_case_row(result, variant),
                           "affected": batch.affected, "input_sha256": hashlib.sha256(path.read_bytes()).hexdigest()[:16],
                           "naive_cause": largest_symptom_diagnosis(config, result.findings) or ""}
                    row.update(vars(score_batch(pipe.db, result.batch_id, batch.truth)))
                    row.update(output_problems(pipe.db, config.contract, result.batch_id))
                    cases.append(row)
                    incidents.extend({
                        "seed": seed, "mode": mode, "variant": row["variant"], "batch_id": i.batch_id,
                        "root_cause": i.root_cause, "category": i.category, "severity": i.severity,
                        "confidence": i.confidence, "affected": i.affected, "strategy": i.strategy, "status": i.status,
                        "retry_count": i.retry_count, "recovery_ms": i.recovery_ms,
                        "records_recovered": i.records_recovered, "records_quarantined": i.records_quarantined,
                        "correct_cause": int(variant is not None and i.root_cause in variant.expected_causes),
                    } for i in result.incidents)
    return cases, incidents


def experiment_d(params: dict[str, Any], work: Path, progress: Progress) -> list[dict[str, Any]]:
    """Scalability. Every run gets its own process, so peak memory is measured in isolation."""
    rows = []
    for repeat in range(params["repeats"]):
        for size in params["sizes"]:
            for layout, faulty in (("batched", False), ("batched", True), ("single_file", True)):
                progress(f"D: repeat {repeat + 1}, {size} records, {layout}, {'faulty' if faulty else 'clean'}")
                with scratch(work, "d") as ws:
                    job = {"size": size, "layout": layout, "faulty": faulty, "repeat": repeat, "workspace": str(ws),
                           "batch_size": params["batch_size"], "fault_every": params["fault_every"]}
                    done = subprocess.run([sys.executable, "-m", "selfheal.benchmark.scale_worker", json.dumps(job)],
                                          capture_output=True, text=True, check=False, timeout=600)
                    if done.returncode:
                        raise RuntimeError(f"scalability worker failed:\n{done.stderr}")
                    rows.append(json.loads(done.stdout.strip().splitlines()[-1]))
    return rows


class RandomFaults(FaultPlan):
    """Each load attempt fails with a fixed probability. The draws are fixed in advance."""

    def __init__(self, draws: np.ndarray) -> None:
        super().__init__()
        self.draws = draws

    def before_chunk(self, attempt: int, chunk: int) -> None:
        if chunk == 1 and self.draws[attempt - 1]:
            raise TransientProcessingError("injected: random worker loss")


ALTERNATIVES: list[tuple[str, str, list[str]]] = [
    ("S04/exact_10pct", "duplicate_records", ["deduplicate", "hold_batch"]),
    ("S18/conflict_2pct", "conflicting_duplicates", ["quarantine_records", "keep_first_version", "hold_batch"]),
    ("S05/optional_15pct", "missing_optional_values", ["impute_placeholder", "impute_mode", "quarantine_records"]),
    ("S11/synonym_20pct", "unexpected_category", ["normalise_values", "quarantine_records", "hold_batch"]),
]


def experiment_e(config: AppConfig, params: dict[str, Any], work: Path, progress: Progress) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Alternative strategies on identical inputs, and the effect of the retry limit."""
    variants, rows, retries = load_scenarios(), [], []
    for key, cause, names in ALTERNATIVES:
        for name in names:
            progress(f"E: {key} with {name}")
            # Limits are lifted so that each strategy is really exercised on the whole fault.
            custom = config.with_overrides(
                settings={"recovery": {"max_total_quarantine_ratio": 1.0}},
                policies={cause: {"strategy": name, "max_affected_ratio": 1.0, "max_quarantine_ratio": 1.0}})
            for seed in params["seeds"]:
                with scratch(work, "e") as ws, Pipeline(ws, custom) as pipe:
                    for n in range(params["warm_up_batches"]):
                        pipe.process_file(write_text(ws / "in" / f"{n}.csv", build_batch(None, seed, n, params["batch_size"]).text))
                    batch = build_batch(variants[key], seed, 500, params["batch_size"])
                    result = pipe.process_file(write_text(ws / "in" / "x.csv", batch.text), batch.hooks)
                    rows.append({"seed": seed, "strategy": name, **_case_row(result, variants[key]),
                                 **vars(score_batch(pipe.db, result.batch_id, batch.truth))})
    p = params["e"]
    draws = np.random.default_rng(4242).random((p["retry_trials"], max(p["retry_limits"]) + 1)) < p["failure_probability"]
    for limit in p["retry_limits"]:
        progress(f"E: retry limit {limit}")
        custom = config.with_overrides(settings={"processing": {"max_retries": limit}})
        with scratch(work, "e_retry") as ws, Pipeline(ws, custom) as pipe:
            for trial in range(p["retry_trials"]):
                batch = build_batch(None, 300, trial, p["retry_batch_size"])
                result = pipe.process_file(write_text(ws / "in" / f"{trial}.csv", batch.text), RandomFaults(draws[trial]))
                retries.append({"retry_limit": limit, "trial": trial, "first_attempt_failed": int(draws[trial][0]),
                                "status": result.status, "retries": sum(i.retry_count for i in result.incidents),
                                "loaded": result.loaded, "recovery_ms": result.recovery_ms,
                                **vars(score_batch(pipe.db, result.batch_id, batch.truth))})
    return rows, retries


def timed(func: Callable[[], Any]) -> tuple[Any, float]:
    started = time.perf_counter()
    value = func()
    return value, round(time.perf_counter() - started, 1)


def save(rows: list[dict[str, Any]], path: Path) -> pd.DataFrame:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame(rows)
    frame.to_csv(path, index=False, lineterminator="\n")
    # Read back, so the report is computed from exactly what was stored.
    return pd.read_csv(path, keep_default_na=True)
