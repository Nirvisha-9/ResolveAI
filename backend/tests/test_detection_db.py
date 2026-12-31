"""End to end against PostgreSQL: scenario in, alerts and evidence out."""

import os
from datetime import timedelta

import pytest
from conftest import AS_OF
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from resolveai.connectors.postgres import TenantConnector
from resolveai.detection.quality import inspect_quality
from resolveai.detection.service import detect, store_alerts
from resolveai.models import Alert
from resolveai.tenants import load_tenant
from resolveai_sim.pipeline import Scenario
from resolveai_sim.worlds import WORLDS

pytestmark = pytest.mark.db
TENANTS = list(WORLDS)


def run(tenant_id):
    tenant = load_tenant(tenant_id)
    last = tenant.last_complete_day(AS_OF)
    with TenantConnector(tenant) as connector:
        result = detect(tenant, connector, AS_OF)
        quality = inspect_quality(connector, last - timedelta(days=4), last, AS_OF)
    return result, {q.day: q for q in quality}


@pytest.mark.parametrize("tenant_id", TENANTS)
@pytest.mark.parametrize("seed", [1, 42, 99])
def test_healthy_data_raises_nothing(load_scenario, tenant_id, seed):
    load_scenario(tenant_id, Scenario.healthy, seed)
    result, quality = run(tenant_id)
    assert result.findings == [] and result.skipped == []
    assert all(q.reconciles for q in quality.values())


# What the evidence must look like on an affected day, for either customer.
SIGNATURES = {
    Scenario.stale_data: lambda q: q.unloaded_rows == q.source_rows and q.runs_succeeded + q.runs_failed == 0,
    Scenario.failed_job: lambda q: (
        q.unloaded_rows == q.source_rows and q.runs_failed == 1 and not q.runs_succeeded
    ),
    Scenario.duplicate_rows: lambda q: q.duplicate_rows > 0 and q.unloaded_rows == 0,
    Scenario.schema_mismatch: lambda q: q.missing_required > 0 and q.unloaded_rows == 0,
    Scenario.missing_partition: lambda q: q.unloaded_rows == q.source_rows and q.runs_succeeded == 1,
    Scenario.business_change: lambda q: q.reconciles and q.runs_succeeded >= 1 and not q.runs_failed,
}


@pytest.mark.parametrize("tenant_id", TENANTS)
@pytest.mark.parametrize("scenario", SIGNATURES)
def test_every_incident_alerts_and_leaves_distinct_evidence(load_scenario, tenant_id, scenario):
    dataset = load_scenario(tenant_id, scenario)
    result, quality = run(tenant_id)
    assert result.findings
    for day in dataset.fault.days:
        assert SIGNATURES[scenario](quality[day]), quality[day]
        others = [name for name, matches in SIGNATURES.items() if name != scenario and matches(quality[day])]
        assert others == []


@pytest.mark.parametrize("tenant_id", TENANTS)
def test_real_decline_alerts_on_the_metric_but_data_checks_are_clean(load_scenario, tenant_id):
    load_scenario(tenant_id, Scenario.business_change)
    result, quality = run(tenant_id)
    assert {f.kind for f in result.findings} == {"metric_deviation"}
    assert all(q.reconciles for q in quality.values())
    for finding in result.findings:
        words = finding.message.lower()
        assert not any(w in words for w in ("fail", "broken", "pipeline", "decline", "cause"))


def test_duplicates_do_not_move_a_ratio(load_scenario):
    """Why FleetCo needs a volume metric beside its completion rate."""
    load_scenario("fleetco", Scenario.duplicate_rows)
    result, _ = run("fleetco")
    assert {f.check_id for f in result.findings} == {"metric:dispatched_count"}


def test_missing_partition_is_caught_while_freshness_looks_fine(load_scenario):
    load_scenario("retailco", Scenario.missing_partition)
    result, _ = run("retailco")
    assert [f.kind for f in result.findings] == ["metric_no_data"]


@pytest.mark.parametrize("tenant_id", TENANTS)
def test_every_metric_query_returns_a_row_for_an_empty_day(load_scenario, tenant_id):
    """Each customer's SQL must show the gap itself, not rely on Python noticing."""
    dataset = load_scenario(tenant_id, Scenario.missing_partition)
    (gap,) = dataset.fault.days
    tenant = load_tenant(tenant_id)
    with TenantConnector(tenant) as connector:
        for metric in tenant.metrics:
            points = connector.metric_history(metric, gap - timedelta(days=1), gap + timedelta(days=1))
            assert [p.sample_size > 0 for p in points] == [True, False, True], metric.id


def test_storing_twice_updates_instead_of_duplicating(load_scenario):
    load_scenario("retailco", Scenario.failed_job)
    result, _ = run("retailco")
    engine = create_engine(os.environ["DATABASE_URL"])
    for _attempt in range(2):
        with Session(engine) as session, session.begin():
            store_alerts(session, result)
    with Session(engine) as session:
        alerts = session.scalars(select(Alert).where(Alert.tenant_id == "retailco")).all()
    engine.dispose()
    assert len(alerts) == len(result.findings) == 2
    assert {a.times_seen for a in alerts} == {2}


def test_day_boundary_follows_the_customer_timezone(load_scenario):
    """RetailCo's day is a New York day, so it must not match a UTC grouping."""
    dataset = load_scenario("retailco", Scenario.healthy)
    tenant = load_tenant("retailco")
    last = tenant.last_complete_day(AS_OF)
    with TenantConnector(tenant) as connector:
        point = connector.metric_history(tenant.metrics[0], last, last)[0]
    records = dataset.days[-1].landing
    expected = sum(r["amount_cents"] for r in records if r["status"] == "completed") / 100
    assert point.sample_size == len(records)
    assert point.value == pytest.approx(expected)
