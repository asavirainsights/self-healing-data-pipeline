"""Evidence-based root-cause classification.

The classifier walks an ordered knowledge base (config/root_causes.yaml). A
cause is proposed when an anchor signal is present, and it then claims the
symptoms it explains. A missing column, for instance, also makes every value in
that column null; the nulls are recorded as evidence and not as a second fault.

Confidence is an evidence score, not a calibrated probability:

    (3 * anchor strength + sum(weight * strength of present supports))
    ------------------------------------------------------------------
              3 + sum(weight of all supports that could apply)
"""

from __future__ import annotations

import numpy as np

from .config import AppConfig
from .models import Finding, Incident, Severity

ANCHOR_WEIGHT = 3.0


def severity_for(base: str, ratio: float) -> str:
    """Raise the severity by one level when at least a quarter of rows are affected."""
    return Severity.raise_one(base) if ratio >= 0.25 and base != Severity.LOW else base


class RootCauseClassifier:
    def __init__(self, config: AppConfig) -> None:
        self.causes = config.root_causes

    def diagnose(self, batch_id: str, findings: list[Finding], total_records: int) -> list[Incident]:
        """Group findings into incidents, one per distinct cause."""
        unexplained = list(findings)
        incidents: list[Incident] = []
        for cause in self.causes:
            anchors = [f for f in unexplained if f.code in cause["anchors"]]
            if not anchors:
                continue
            columns = {f.column for f in anchors if f.column}

            def related(codes: object) -> list[Finding]:
                """Unclaimed findings with one of the codes, within the cause's scope."""
                return [f for f in unexplained if f.code in codes
                        and (cause["scope"] == "batch" or f.column in columns)]

            supports = related(cause.get("supports", {}))
            explained = related(cause.get("explains", []))
            confidence = self._confidence(cause, anchors, supports)
            evidence = list({id(f): f for f in [*anchors, *supports, *explained]}.values())
            claimed = {id(f) for f in [*anchors, *explained]}

            rows = [f.rows for f in evidence if f.rows is not None]
            distinct = len(np.unique(np.concatenate(rows))) if rows else 0
            affected = max(distinct, *(f.affected for f in evidence))
            unexplained = [f for f in unexplained if id(f) not in claimed]
            ratio = affected / total_records if total_records else 1.0
            incidents.append(Incident(
                batch_id=batch_id, root_cause=cause["id"], category=cause["category"],
                severity=severity_for(cause["severity"], ratio), confidence=confidence,
                findings=evidence, columns=sorted(columns), affected=affected,
                recommended_action=cause["action"],
                explanation=self._explain(anchors, [f for f in evidence if f not in anchors])))
        # Any symptom no cause accounts for must still surface.
        if unexplained:
            affected = max(f.affected for f in unexplained)
            incidents.append(Incident(
                batch_id=batch_id, root_cause="unclassified", category="unknown", severity=Severity.HIGH,
                confidence=0.0, findings=unexplained, columns=sorted({f.column for f in unexplained if f.column}),
                affected=affected, recommended_action="Hold the batch for manual inspection",
                explanation=self._explain(unexplained, [])))
        return incidents

    @staticmethod
    def _confidence(cause: dict, anchors: list[Finding], supports: list[Finding]) -> float:
        strongest: dict[str, float] = {}
        for item in supports:
            strongest[item.code] = max(strongest.get(item.code, 0.0), item.strength)
        weights = dict(cause.get("supports", {}))
        # Signals in an "alternatives" group exclude each other, so only one can be expected.
        for group in cause.get("alternatives", []):
            keep = next((c for c in group if c in strongest), group[0])
            weights = {c: w for c, w in weights.items() if c not in group or c == keep}
        score = ANCHOR_WEIGHT * max(f.strength for f in anchors)
        score += sum(w * strongest.get(code, 0.0) for code, w in weights.items())
        score /= ANCHOR_WEIGHT + sum(weights.values())
        return round(float(np.clip(score, 0.0, 1.0)), 3)

    @staticmethod
    def _explain(anchors: list[Finding], others: list[Finding]) -> str:
        text = "; ".join(f.message for f in anchors)
        if others:
            text += ". Consistent with: " + "; ".join(f.message for f in others)
        return text


def largest_symptom_diagnosis(config: AppConfig, findings: list[Finding]) -> str | None:
    """Comparison baseline: blame the symptom that touches the most rows.

    It ignores how symptoms relate to each other. Used only in the evaluation.
    """
    if not findings:
        return None
    top = max(findings, key=lambda f: (f.affected, f.strength))
    for cause in config.root_causes:
        if top.code in cause["anchors"]:
            return cause["id"]
    for cause in config.root_causes:
        if top.code in cause.get("explains", []):
            return cause["id"]
    return None
