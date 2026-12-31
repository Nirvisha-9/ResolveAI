"""Alert rules, without a database."""

from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import ValidationError

from resolveai.connectors.contracts import FreshnessRow, MetricPoint
from resolveai.detection.rules import AlertKind, Severity, check_freshness, check_metric
from resolveai.tenants import Freshness, Metric, load_tenant

DAY = date(2026, 6, 29)
NOW = datetime(2026, 6, 30, 12, tzinfo=UTC)
LIMITS = Freshness(warning_hours=26, critical_hours=48)


def metric(**changes) -> Metric:
    base = {
        "id": "m",
        "label": "Metric",
        "unit": "x",
        "definition": "",
        "query": "q",
        "baseline": {"method": "trailing", "periods": 5},
        "comparison": "relative",
        "drop": {"warning": 0.2, "critical": 0.4},
        "rise": {"warning": 0.3, "critical": 0.6},
    }
    return Metric.model_validate(base | changes)


def series(*values, sample=10):
    """Daily points ending on DAY."""
    first = DAY - timedelta(days=len(values) - 1)
    return [
        MetricPoint(day=first + timedelta(days=i), value=v, sample_size=0 if v is None else sample)
        for i, v in enumerate(values)
    ]


@pytest.mark.parametrize(
    ("hours", "expected"),
    [(25.9, None), (26, Severity.warning), (47.9, Severity.warning), (48, Severity.critical)],
)
def test_freshness_boundaries(hours, expected):
    row = FreshnessRow(last_loaded_at=NOW - timedelta(hours=hours), last_event_at=None)
    finding = check_freshness(row, LIMITS, NOW)
    assert (finding.severity if finding else None) == expected


def test_never_loaded_is_critical():
    finding = check_freshness(FreshnessRow(last_loaded_at=None, last_event_at=None), LIMITS, NOW)
    assert finding.severity is Severity.critical


@pytest.mark.parametrize(
    ("value", "expected"),
    [(81, None), (79, Severity.warning), (59, Severity.critical), (129, None), (131, Severity.warning)],
)
def test_drop_and_rise_have_separate_thresholds(value, expected):
    findings, _ = check_metric(metric(), series(100, 100, 100, 100, 100, value), [DAY])
    assert (findings[0].severity if findings else None) == expected


def test_absolute_comparison_uses_points_not_percent():
    ratio = metric(comparison="absolute", drop={"warning": 0.06, "critical": 0.15})
    assert not check_metric(ratio, series(0.95, 0.95, 0.95, 0.90), [DAY])[0]
    assert check_metric(ratio, series(0.95, 0.95, 0.95, 0.88), [DAY])[0]


def test_one_bad_day_in_history_does_not_move_the_baseline():
    findings, _ = check_metric(metric(), series(100, 100, 5, 100, 100, 60), [DAY])
    assert findings[0].expected == 100


def test_same_weekday_baseline_ignores_other_weekdays():
    weekly = metric(baseline={"method": "same_weekday", "periods": 4})
    values = [200 if n % 7 == 0 else 100 for n in range(28, -1, -1)]  # this weekday is always double
    assert check_metric(weekly, series(*values), [DAY]) == ([], [])


def test_missing_value_is_no_data_not_zero():
    findings, _ = check_metric(metric(), series(100, 100, 100, None), [DAY])
    assert findings[0].kind is AlertKind.metric_no_data


def test_short_history_is_reported_not_passed_silently():
    findings, skipped = check_metric(metric(), series(100, 100, 5), [DAY])
    assert findings == [] and "not enough history" in skipped[0]


def test_config_rejects_typos_and_inverted_thresholds():
    with pytest.raises(ValidationError):
        metric(tresholds={})
    with pytest.raises(ValidationError):
        metric(drop={"warning": 0.5, "critical": 0.1})


@pytest.mark.parametrize("bad", ["../retailco", "RETAILCO", "retailco/../fleetco", "", "nobody"])
def test_bad_tenant_ids_are_rejected(bad):
    with pytest.raises(ValueError):
        load_tenant(bad)
