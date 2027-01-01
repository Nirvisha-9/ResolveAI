"""Alert rules. Pure functions: rows and thresholds in, findings out.

An alert states a symptom ("revenue is 45% below expected"). It never names a
cause. A broken pipeline and a real sales decline produce the same symptom, so
separating them is the investigation's job, using evidence this layer has not
looked at.
"""

from datetime import date, datetime, timedelta
from enum import StrEnum
from statistics import median

from pydantic import BaseModel, ConfigDict

from resolveai.connectors.contracts import FreshnessRow, MetricPoint
from resolveai.detection.quality import DayQuality
from resolveai.tenants import Freshness, Metric, Threshold

MIN_BASELINE_POINTS = 3


class Severity(StrEnum):
    warning = "warning"
    critical = "critical"


class AlertKind(StrEnum):
    data_freshness = "data_freshness"
    metric_no_data = "metric_no_data"
    metric_deviation = "metric_deviation"
    data_quality = "data_quality"


class Finding(BaseModel):
    model_config = ConfigDict(frozen=True)

    check_id: str
    kind: AlertKind
    severity: Severity
    subject: str  # what the alert is about: a day, or the last load time
    subject_day: date | None = None
    observed: float | None = None
    expected: float | None = None
    deviation: float | None = None
    message: str


def grade(size: float, threshold: Threshold) -> Severity | None:
    if size >= threshold.critical:
        return Severity.critical
    if size >= threshold.warning:
        return Severity.warning
    return None


def check_freshness(row: FreshnessRow, config: Freshness, as_of: datetime) -> Finding | None:
    if row.last_loaded_at is None:
        return Finding(
            check_id="freshness",
            kind=AlertKind.data_freshness,
            severity=Severity.critical,
            subject="never_loaded",
            message="No data has ever been loaded.",
        )
    hours = (as_of - row.last_loaded_at).total_seconds() / 3600
    severity = grade(hours, Threshold(warning=config.warning_hours, critical=config.critical_hours))
    if severity is None:
        return None
    return Finding(
        check_id="freshness",
        kind=AlertKind.data_freshness,
        severity=severity,
        subject=row.last_loaded_at.isoformat(),
        observed=round(hours, 2),
        expected=config.warning_hours,
        message=f"Last load was {hours:.1f} hours ago; the limit is {config.warning_hours:g} hours.",
    )


def expected_value(metric: Metric, history: dict[date, MetricPoint], day: date) -> float | None:
    """Median of comparable earlier days.

    Median rather than mean, so one bad day in the history barely moves it.
    """
    step = 7 if metric.baseline.method == "same_weekday" else 1
    earlier = (history.get(day - timedelta(days=step * n)) for n in range(1, metric.baseline.periods + 1))
    values = [p.value for p in earlier if p and p.value is not None and p.sample_size > 0]
    return median(values) if len(values) >= MIN_BASELINE_POINTS else None


def check_metric(
    metric: Metric, points: list[MetricPoint], days: list[date]
) -> tuple[list[Finding], list[str]]:
    """Returns findings plus notes on days that could not be judged."""
    history = {p.day: p for p in points}
    findings: list[Finding] = []
    skipped: list[str] = []
    check_id = f"metric:{metric.id}"

    for day in days:
        expected = expected_value(metric, history, day)
        point = history.get(day)

        if point is None or point.sample_size == 0 or point.value is None:
            findings.append(
                Finding(
                    check_id=check_id,
                    kind=AlertKind.metric_no_data,
                    severity=Severity.critical,
                    subject=day.isoformat(),
                    subject_day=day,
                    expected=expected,
                    message=f"{metric.label} has no value for {day}.",
                )
            )
            continue

        if expected is None or (metric.comparison == "relative" and expected == 0):
            # Say so, instead of letting "not checked" look like "healthy".
            skipped.append(f"{check_id} {day}: not enough history for a baseline")
            continue

        difference = point.value - expected
        deviation = difference / abs(expected) if metric.comparison == "relative" else difference
        severity = grade(abs(deviation), metric.drop if deviation < 0 else metric.rise)
        if severity is None:
            continue
        direction = "below" if deviation < 0 else "above"
        size = (
            f"{abs(deviation):.0%}"
            if metric.comparison == "relative"
            else f"{abs(deviation) * 100:.1f} points"
        )
        findings.append(
            Finding(
                check_id=check_id,
                kind=AlertKind.metric_deviation,
                severity=severity,
                subject=day.isoformat(),
                subject_day=day,
                observed=point.value,
                expected=expected,
                deviation=deviation,
                message=f"{metric.label} on {day} is {size} {direction} its expected value.",
            )
        )
    return findings, skipped


def check_quality(rows: list[DayQuality]) -> list[Finding]:
    """One warning per day on which reporting does not match what the source sent.

    Always a warning: it catches problems too small to move a metric, and a
    metric alert supplies the critical severity when the effect is large.
    """
    findings = []
    for row in rows:
        if row.reconciles:
            continue
        counts = (
            (row.unloaded_rows, "not loaded"),
            (row.duplicate_rows, "duplicated"),
            (row.missing_required, "missing a required value"),
        )
        detail = ", ".join(f"{count} {label}" for count, label in counts if count)
        findings.append(
            Finding(
                check_id="quality",
                kind=AlertKind.data_quality,
                severity=Severity.warning,
                subject=row.day.isoformat(),
                subject_day=row.day,
                observed=row.unloaded_rows + row.duplicate_rows + row.missing_required,
                expected=0,
                message=f"Rows for {row.day} do not match the source: {detail}.",
            )
        )
    return findings
