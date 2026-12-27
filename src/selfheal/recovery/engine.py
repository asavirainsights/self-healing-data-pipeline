"""Select a recovery strategy for each incident and apply it if it is safe."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from ..config import AppConfig
from ..models import Incident
from .strategies import STRATEGIES, StrategyOutcome, UnsafeRecovery, WorkingCopy

HOLDING = {"hold_batch", "reject_input"}
PROCESSING = {"rollback_and_retry", "rollback_only"}


@dataclass
class Decision:
    """The chosen strategy and why it was chosen."""

    incident: Incident
    strategy: str
    recovery_class: str
    safe: bool
    reason: str


@dataclass
class RepairResult:
    applied: bool
    reveals: bool = False
    blocked_by: list[Decision] = field(default_factory=list)
    attempts: list[dict[str, Any]] = field(default_factory=list)


class RecoveryEngine:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        for cause, policy in config.policies.items():
            if policy["strategy"] not in STRATEGIES.keys() | HOLDING | PROCESSING:
                raise ValueError(f"policy {cause}: unknown strategy {policy['strategy']}")

    def decide(self, incident: Incident, received: int) -> Decision:
        """Pick the configured strategy, or hold the batch if a safety condition fails."""
        policy = self.config.policies[incident.root_cause]
        name, kind = policy["strategy"], policy["recovery_class"]
        if name in HOLDING:
            return Decision(incident, name, kind, False, "needs a person: " + incident.recommended_action)
        if name in PROCESSING:
            return Decision(incident, name, kind, name == "rollback_and_retry", incident.recommended_action)
        ratio = incident.affected / max(received, 1)
        limit = policy.get("max_affected_ratio", 1.0)
        if ratio > limit:
            return Decision(incident, "hold_batch", kind, False,
                            f"{ratio:.1%} of rows affected, limit for {name} is {limit:.0%}")
        minimum = policy.get("min_confidence", 0.0)
        if incident.confidence < minimum:
            return Decision(incident, "hold_batch", kind, False,
                            f"evidence score {incident.confidence} is below {minimum}")
        return Decision(incident, name, kind, True, f"within safety limits for {name}")

    def repair(self, copy: WorkingCopy, incidents: list[Incident]) -> RepairResult:
        """Apply all repairs to the working copy.

        If any incident cannot be handled safely, `applied` is False and the
        caller must discard the working copy.
        """
        decisions = [self.decide(i, copy.received) for i in incidents]
        for decision in decisions:
            decision.incident.strategy = decision.strategy
            decision.incident.note = decision.reason
        blocked = [d for d in decisions if not d.safe]
        if blocked:
            return RepairResult(False, blocked_by=blocked)

        attempts: list[dict[str, Any]] = []
        for decision in sorted(decisions, key=lambda d: STRATEGIES[d.strategy].order):
            incident = decision.incident
            started = time.perf_counter()
            try:
                outcome = STRATEGIES[decision.strategy].apply(copy, incident, self.config.policies[incident.root_cause])
                self._check_total_quarantine(copy)
            except UnsafeRecovery as exc:
                attempts.append(self._attempt(incident, decision.strategy, started, "UNSAFE", str(exc)))
                decision.safe, decision.reason, decision.strategy = False, str(exc), "hold_batch"
                incident.strategy, incident.note = "hold_batch", str(exc)
                return RepairResult(False, blocked_by=[decision], attempts=attempts)
            self._apply_outcome(incident, outcome)
            attempts.append(self._attempt(incident, decision.strategy, started, "APPLIED", outcome.note))
        reveals = any(STRATEGIES[d.strategy].reveals for d in decisions)
        return RepairResult(True, reveals, attempts=attempts)

    def _check_total_quarantine(self, copy: WorkingCopy) -> None:
        limit = self.config.settings["recovery"]["max_total_quarantine_ratio"]
        share = sum(s.disposition == "QUARANTINED" for s in copy.set_aside) / max(copy.received, 1)
        if share > limit:
            raise UnsafeRecovery(f"{share:.1%} of the batch would be quarantined, limit is {limit:.0%}")

    @staticmethod
    def _apply_outcome(incident: Incident, outcome: StrategyOutcome) -> None:
        incident.records_recovered = outcome.recovered
        incident.records_quarantined = outcome.quarantined
        incident.note = outcome.note

    @staticmethod
    def _attempt(incident: Incident, strategy: str, started: float, outcome: str, detail: str) -> dict[str, Any]:
        return {"incident_id": incident.incident_id, "batch_id": incident.batch_id, "attempt": 1,
                "strategy": strategy, "duration_ms": (time.perf_counter() - started) * 1000,
                "outcome": outcome, "detail": detail}
