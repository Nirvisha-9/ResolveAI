"""What a diagnosis contains, and the checks it must pass before anyone sees it.

The model proposes and this module decides. Every check is ordinary code reading
stored evidence, so text that fools the model does not change the outcome.
"""

from collections.abc import Callable
from datetime import date
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from resolveai.detection.quality import DayQuality
from resolveai.detection.rules import AlertKind
from resolveai.tools import OPENING_TOOL, AlertRow, EvidenceRecord


class CauseKind(StrEnum):
    load_not_started = "load_not_started"
    load_failed = "load_failed"
    loaded_rows_missing = "loaded_rows_missing"  # the run succeeded, yet rows are absent
    duplicate_load = "duplicate_load"
    missing_required_values = "missing_required_values"
    business_change = "business_change"
    unknown = "unknown"


class Confidence(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Fact(Part):
    statement: str = Field(min_length=1, max_length=500)
    evidence_ids: list[str] = Field(min_length=1)


class Hypothesis(Part):
    """Something plausible that the evidence does not prove."""

    statement: str = Field(min_length=1, max_length=500)
    evidence_ids: list[str] = []
    how_to_check: str = Field(min_length=1, max_length=500)


class Cause(Part):
    kind: CauseKind
    days: list[date]
    confidence: Confidence
    evidence_ids: list[str] = Field(min_length=1)


class Diagnosis(Part):
    summary: str = Field(min_length=1, max_length=1000)
    causes: list[Cause]  # a list, because incidents can overlap
    facts: list[Fact] = Field(min_length=1)
    hypotheses: list[Hypothesis]
    uncertainty: list[str] = Field(min_length=1)  # always state what is not known

    def cited(self) -> set[str]:
        return {e for part in (*self.causes, *self.facts, *self.hypotheses) for e in part.evidence_ids}


class Review(BaseModel):
    diagnosis: Diagnosis | None
    problems: list[str]  # the draft is wrong; the model may try again
    escalate: list[str]  # the draft is honest, but a person has to take over


# What the data of a day must look like before a cause may be claimed for it.
SUPPORT: dict[CauseKind, Callable[[DayQuality], bool]] = {
    CauseKind.load_not_started: lambda q: q.unloaded_rows > 0 and q.runs_succeeded + q.runs_failed == 0,
    CauseKind.load_failed: lambda q: q.unloaded_rows > 0 and q.runs_failed > 0 and q.runs_succeeded == 0,
    CauseKind.loaded_rows_missing: lambda q: q.unloaded_rows > 0 and q.runs_succeeded > 0,
    CauseKind.duplicate_load: lambda q: q.duplicate_rows > 0,
    CauseKind.missing_required_values: lambda q: q.missing_required > 0,
    CauseKind.business_change: lambda q: q.reconciles and q.source_rows > 0 and q.runs_succeeded > 0,
}
NOT_LOADED = {CauseKind.load_not_started, CauseKind.load_failed, CauseKind.loaded_rows_missing}


def alerts_in(evidence: list[EvidenceRecord]) -> list[AlertRow]:
    return [AlertRow.model_validate(r) for e in evidence if e.tool == OPENING_TOOL for r in e.rows]


def quality_by_day(evidence: list[EvidenceRecord]) -> dict[date, DayQuality]:
    rows = [DayQuality.model_validate(r) for e in evidence if e.tool == "check_data_quality" for r in e.rows]
    return {row.day: row for row in rows}


def review(draft: dict[str, Any], evidence: list[EvidenceRecord]) -> Review:
    try:
        diagnosis = Diagnosis.model_validate(draft)
    except ValidationError as error:
        problems = [f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in error.errors()]
        return Review(diagnosis=None, problems=problems[:10], escalate=[])

    known = {e.evidence_id: e for e in evidence}
    problems = [f"evidence {e[:40]!r} does not exist" for e in sorted(diagnosis.cited() - known.keys())]
    for part in (*diagnosis.facts, *diagnosis.causes):
        for cited in part.evidence_ids:
            if cited in known and known[cited].status == "error":
                problems.append(f"evidence {cited} is a failed call and supports nothing")

    alerts = alerts_in(evidence)
    for cause in diagnosis.causes:
        if cause.kind is not CauseKind.unknown:
            problems += _unsupported(cause, [known[e] for e in cause.evidence_ids if e in known], alerts)
    if problems:
        return Review(diagnosis=None, problems=problems[:10], escalate=[])
    return Review(diagnosis=diagnosis, problems=[], escalate=_reasons_to_escalate(diagnosis, alerts))


def _unsupported(cause: Cause, cited: list[EvidenceRecord], alerts: list[AlertRow]) -> list[str]:
    problems = []
    quality = quality_by_day(cited)
    if not cause.days:
        problems.append(f"{cause.kind} names no days")
    for day in cause.days:
        if day not in quality:
            problems.append(f"{cause.kind} on {day} cites no data-quality evidence for that day")
        elif not SUPPORT[cause.kind](quality[day]):
            problems.append(f"{cause.kind} on {day} is contradicted by the cited evidence")
        elif cause.kind is CauseKind.business_change and not any(
            a.kind == AlertKind.metric_deviation and a.subject_day == day for a in alerts
        ):
            problems.append(f"business_change on {day} has no metric alert for that day")
    if cause.confidence is Confidence.high and len({e.tool for e in cited if e.status == "ok"}) < 2:
        problems.append(f"{cause.kind} claims high confidence from a single kind of evidence")
    return problems


def _reasons_to_escalate(diagnosis: Diagnosis, alerts: list[AlertRow]) -> list[str]:
    reasons = []
    if not diagnosis.causes:
        reasons.append("no cause was found")
    for cause in diagnosis.causes:
        if cause.kind is CauseKind.unknown:
            reasons.append("the cause is unknown")
        elif cause.confidence is Confidence.low:
            reasons.append(f"confidence in {cause.kind} is low")
    for alert in alerts:
        if alert.subject_day is None:  # a freshness alert is about the last load, not about a day
            explained = any(c.kind in NOT_LOADED for c in diagnosis.causes)
        else:
            kinds = {c.kind for c in diagnosis.causes if alert.subject_day in c.days} - {CauseKind.unknown}
            # A change in the business cannot explain rows that do not reconcile.
            explained = bool(
                kinds - {CauseKind.business_change} if alert.kind == AlertKind.data_quality else kinds
            )
        if not explained:
            reasons.append(f"not explained: {alert.message}")
    return list(dict.fromkeys(reasons))


def fallback(evidence: list[EvidenceRecord], problems: list[str]) -> Diagnosis:
    """What a person receives when no acceptable diagnosis was produced. Written by code, not a model."""
    alerts = alerts_in(evidence)
    opening = [e.evidence_id for e in evidence if e.tool == OPENING_TOOL]
    failed = [f"{e.tool} failed: {e.error}" for e in evidence if e.status == "error"]
    return Diagnosis(
        summary="No diagnosis met the evidence requirements. A person needs to investigate.",
        causes=[],
        facts=[Fact(statement=f"{len(alerts)} alert(s) are open on this incident.", evidence_ids=opening)],
        hypotheses=[],
        uncertainty=[*problems, *failed] or ["The cause is unknown."],
    )
