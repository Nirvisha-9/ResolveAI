"""Isolation is enforced by PostgreSQL grants, not by our code remembering to filter."""

from datetime import date

import psycopg
import pytest
from sqlalchemy.exc import OperationalError

from resolveai.connectors import postgres
from resolveai.connectors.postgres import RowLimitExceeded, TenantConnector
from resolveai.tenants import load_tenant
from resolveai_sim.pipeline import Scenario

pytestmark = pytest.mark.db

DENIED = [
    ("RETAILCO_READER_URL", "SELECT * FROM fleetco.delivery_events"),
    ("FLEETCO_READER_URL", "SELECT * FROM retailco.orders"),
    ("RETAILCO_READER_URL", "SELECT * FROM platform.alerts"),
    ("RETAILCO_READER_URL", "SELECT * FROM eval_private.scenario_labels"),
    ("DATABASE_URL", "SELECT * FROM eval_private.scenario_labels"),
    ("DATABASE_URL", "SELECT * FROM retailco.orders"),
    ("DATABASE_URL", "DELETE FROM platform.alerts"),
    ("RETAILCO_READER_URL", "DELETE FROM retailco.orders"),
    ("RETAILCO_READER_URL", "CREATE TABLE retailco.x (id int)"),
    ("RETAILCO_REPAIR_URL", "DELETE FROM retailco.orders_landing"),
    ("RETAILCO_REPAIR_URL", "UPDATE retailco.orders SET amount_cents = 0"),
    ("RETAILCO_REPAIR_URL", "DELETE FROM retailco.resolveai_repairs"),
    ("RETAILCO_REPAIR_URL", "SELECT * FROM fleetco.delivery_events"),
    ("RETAILCO_REPAIR_URL", "SELECT * FROM platform.actions"),
]


@pytest.mark.parametrize(("role", "statement"), DENIED)
def test_database_refuses(connect, role, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        connect(role).execute(statement)


def test_only_the_eval_role_reads_the_answer_key(connect, load_scenario):
    load_scenario("retailco", Scenario.duplicate_rows)
    row = connect("EVAL_DATABASE_URL").execute(
        "SELECT scenario FROM eval_private.scenario_labels WHERE tenant_id = 'retailco'"
    )
    assert row.fetchone() == ("duplicate_rows",)


@pytest.mark.parametrize("scenario", [s for s in Scenario if s is not Scenario.healthy])
def test_scenario_name_never_appears_in_logs_the_agent_can_read(connect, load_scenario, scenario):
    load_scenario("retailco", scenario)
    messages = connect("RETAILCO_READER_URL").execute("SELECT message FROM retailco.pipeline_logs")
    joined = " ".join(m for (m,) in messages).lower()
    for word in (scenario.value, scenario.value.replace("_", " "), "inject", "simulat", "synthetic"):
        assert word not in joined


def test_arguments_are_bound_not_pasted_into_sql(load_scenario):
    load_scenario("retailco", Scenario.healthy)
    with TenantConnector(load_tenant("retailco")) as connector:
        assert connector.pipeline_logs("ing-20260629-01")
        assert connector.pipeline_logs("x' OR '1'='1") == []


def test_row_limit_raises_instead_of_truncating(load_scenario, monkeypatch):
    load_scenario("retailco", Scenario.healthy)
    monkeypatch.setattr(postgres, "MAX_ROWS", 5)
    tenant = load_tenant("retailco")
    with TenantConnector(tenant) as connector, pytest.raises(RowLimitExceeded):
        connector.metric_history(tenant.metrics[0], date(2026, 6, 1), date(2026, 6, 10))


def test_long_or_backwards_ranges_are_refused(database):
    with TenantConnector(load_tenant("retailco")) as connector:
        with pytest.raises(ValueError):
            connector.reconciliation(date(2020, 1, 1), date(2026, 1, 1))
        with pytest.raises(ValueError):
            connector.reconciliation(date(2026, 1, 2), date(2026, 1, 1))


def test_slow_queries_are_cancelled(database, tmp_path):
    connector = TenantConnector(load_tenant("retailco"), timeout_ms=100)
    (tmp_path / "slow.sql").write_text("SELECT pg_sleep(3)")
    connector._queries = tmp_path
    with connector, pytest.raises(OperationalError, match="statement timeout"):
        connector._run("slow", postgres.LogLine)
