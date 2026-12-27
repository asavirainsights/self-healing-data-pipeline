"""Run injected batches through a pipeline and compare with expectations.

Shared by the dashboard, the demo and the benchmark, so all three show the same
behaviour.
"""

from __future__ import annotations

from dataclasses import dataclass

from .generation import write_text
from .injection import InjectedBatch, Variant, build_batch
from .models import BatchResult, utc_now
from .pipeline import Pipeline


@dataclass
class SimulationOutcome:
    injected: InjectedBatch
    result: BatchResult

    @property
    def detection_match(self) -> bool:
        """The diagnosed causes are exactly the injected ones."""
        return self.result.causes == set(self.injected.variant.expected_causes if self.injected.variant else ())

    @property
    def recovery_match(self) -> bool:
        expected = self.injected.variant.expected_status if self.injected.variant else "COMPLETED"
        return self.result.status == expected


def next_batch_number(pipeline: Pipeline) -> int:
    """A number not used before in this workspace, so every simulation gets new data."""
    return int(pipeline.db.scalar("SELECT COUNT(*) FROM ingestion_history")) + 1


def run_simulation(pipeline: Pipeline, variant: Variant | None, seed: int, batch_no: int, size: int) -> SimulationOutcome:
    """Write one (possibly faulty) file, process it and record expected against actual."""
    injected = build_batch(variant, seed, batch_no, size)
    label = variant.key.replace("/", "_") if variant else "clean"
    path = write_text(pipeline.workspace / "incoming" / f"{batch_no:04d}_{label}.csv", injected.text)
    outcome = SimulationOutcome(injected, pipeline.process_file(path, injected.hooks))
    if variant:
        with pipeline.db.transaction():
            pipeline.db.insert("failure_injections", {
                "batch_id": outcome.result.batch_id, "scenario_id": variant.scenario_id, "variant": variant.name,
                "category": variant.category, "seed": seed, "affected": injected.affected, "config": variant.params,
                "expected_causes": sorted(variant.expected_causes), "actual_causes": sorted(outcome.result.causes),
                "expected_status": variant.expected_status, "actual_status": outcome.result.status,
                "detection_match": int(outcome.detection_match), "recovery_match": int(outcome.recovery_match),
                "recorded_at": utc_now()})
    return outcome


def warm_up(pipeline: Pipeline, seed: int, size: int, batches: int = 8) -> list[BatchResult]:
    """Load clean batches so the statistical checks have a baseline."""
    first = next_batch_number(pipeline)
    return [run_simulation(pipeline, None, seed, n, size).result for n in range(first, first + batches)]
