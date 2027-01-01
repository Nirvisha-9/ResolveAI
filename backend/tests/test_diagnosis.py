"""The review that stands between a model's draft and a person. No database."""

from datetime import UTC, date, datetime

import pytest

from resolveai.agent.diagnosis import fallback, review

DAY, EARLIER = "2026-06-29", "2026-06-28"


def evidence(evidence_id, tool, rows, status="ok"):
    from resolveai.tools import EvidenceRecord

    return EvidenceRecord(
        evidence_id=evidence_id,
        seq=0,
        tool=tool,
        arguments={},
        source="s",
        trusted=True,
        status=status,
        error="no answer" if status == "error" else None,
        attempts=1,
        rows=rows,
        retrieved_at=datetime(2026, 6, 30, tzinfo=UTC),
    )


def alert(kind, day):
    return {
        "alert_id": "00000000-0000-0000-0000-000000000001",
        "check_id": "c",
        "kind": kind,
        "severity": "critical",
        "subject_day": day,
        "observed": 1,
        "expected": 2,
        "deviation": -0.5,
        "message": f"{kind} {day}",
    }


def quality(day=DAY, **changes):
    clean = {
        "source_rows": 100,
        "loaded_rows": 100,
        "unloaded_rows": 0,
        "duplicate_rows": 0,
        "missing_required": 0,
        "runs_succeeded": 1,
        "runs_failed": 0,
    }
    return {"day": day} | clean | changes


def case(alerts, days):
    return [
        evidence("ev-alerts", "get_incident_alerts", alerts),
        evidence("ev-quality", "check_data_quality", days),
        evidence("ev-runs", "get_pipeline_runs", [{}]),
        evidence("ev-broken", "get_pipeline_logs", [], "error"),
    ]


def draft(kind, days=(DAY,), confidence="high", cites=("ev-quality", "ev-runs"), **changes):
    cause = {"kind": kind, "days": list(days), "confidence": confidence, "evidence_ids": list(cites)}
    return {
        "summary": "s",
        "causes": [cause],
        "facts": [{"statement": "f", "evidence_ids": ["ev-alerts"]}],
        "hypotheses": [],
        "uncertainty": ["u"],
    } | changes


DUPLICATES = case([alert("data_quality", DAY)], [quality(duplicate_rows=5, loaded_rows=105)])
DECLINE = case([alert("metric_deviation", DAY)], [quality()])


@pytest.mark.parametrize(("records", "kind"), [(DUPLICATES, "duplicate_load"), (DECLINE, "business_change")])
def test_supported_diagnosis_is_accepted(records, kind):
    result = review(draft(kind), records)
    assert result.diagnosis and not result.problems and not result.escalate


@pytest.mark.parametrize(
    ("records", "proposal", "problem"),
    [
        (DUPLICATES, draft("duplicate_load", cites=["ev-quality", "ev-made-up"]), "does not exist"),
        (DUPLICATES, draft("business_change"), "contradicted"),
        (DECLINE, draft("load_failed"), "contradicted"),
        (DUPLICATES, draft("duplicate_load", cites=["ev-runs", "ev-alerts"]), "cites no data-quality"),
        (DUPLICATES, draft("duplicate_load", days=[EARLIER]), "cites no data-quality"),
        (DUPLICATES, draft("duplicate_load", days=[]), "names no days"),
        (DUPLICATES, draft("duplicate_load", cites=["ev-quality"]), "single kind of evidence"),
        (
            DUPLICATES,
            draft("duplicate_load", facts=[{"statement": "f", "evidence_ids": ["ev-broken"]}]),
            "failed call",
        ),
        (DUPLICATES, draft("duplicate_load", facts=[{"statement": "f", "evidence_ids": []}]), "too_short"),
        (DUPLICATES, draft("duplicate_load", uncertainty=[]), "uncertainty"),
        (DUPLICATES, draft("sabotage"), "causes"),
        (DUPLICATES, {}, "missing"),
    ],
)
def test_unsupported_draft_is_rejected(records, proposal, problem):
    result = review(proposal, records)
    assert result.diagnosis is None
    assert any(problem in p for p in result.problems), result.problems


def test_business_change_needs_a_metric_that_moved():
    records = case([alert("data_quality", DAY)], [quality()])
    assert "no metric alert" in review(draft("business_change"), records).problems[0]


@pytest.mark.parametrize(
    ("proposal", "reason"),
    [
        (draft("duplicate_load", confidence="low"), "low"),
        (draft("unknown"), "unknown"),
        (draft("duplicate_load", causes=[]), "no cause"),
    ],
)
def test_honest_doubt_goes_to_a_person(proposal, reason):
    result = review(proposal, DUPLICATES)
    assert result.diagnosis and any(reason in r for r in result.escalate)


def test_an_unexplained_alert_forces_escalation():
    """Overlap: explaining one of two problems is not a complete diagnosis."""
    records = case(
        [alert("data_quality", DAY), alert("metric_deviation", EARLIER)],
        [quality(duplicate_rows=5), quality(EARLIER)],
    )
    partial = review(draft("duplicate_load"), records)
    assert partial.escalate == [f"not explained: metric_deviation {EARLIER}"]

    both = draft("duplicate_load")
    both["causes"] += draft("business_change", [EARLIER])["causes"]
    assert review(both, records).escalate == []


def test_stale_data_alert_is_not_explained_by_a_business_change():
    records = case([alert("data_freshness", None), alert("metric_deviation", DAY)], [quality()])
    assert review(draft("business_change"), records).escalate == ["not explained: data_freshness None"]


def test_fallback_is_itself_a_valid_diagnosis():
    safe = fallback(DUPLICATES, ["reason"])
    assert safe.causes == [] and "reason" in safe.uncertainty
    assert safe.cited() <= {e.evidence_id for e in DUPLICATES}
    assert date.fromisoformat(DAY)
