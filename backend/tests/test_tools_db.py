"""Tools: what the model can ask for, and what gets recorded."""

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import OperationalError

from resolveai import tools
from resolveai.connectors.postgres import TenantConnector
from resolveai.tools import TOOLS, call_tool, list_evidence
from resolveai_sim.pipeline import Scenario

pytestmark = pytest.mark.db
WINDOW = {"start": "2026-06-27", "end": "2026-06-29"}


def test_no_tool_lets_the_model_name_a_customer_sql_or_the_time():
    for name, tool in TOOLS.items():
        schema = tool.args.model_json_schema()
        assert schema["additionalProperties"] is False, name
        for field in schema["properties"]:
            assert not any(word in field for word in ("tenant", "customer", "sql", "as_of")), (name, field)


def test_result_is_recorded_with_id_source_and_time(open_case):
    ctx = open_case("retailco", Scenario.failed_job)
    before = datetime.now(UTC)
    record = call_tool(ctx, 1, "check_data_quality", WINDOW, 2)
    assert record.status == "ok" and len(record.rows) == 3
    assert record.source == "tenants/retailco/queries/reconciliation.sql"
    assert before <= record.retrieved_at <= datetime.now(UTC)
    assert list_evidence(ctx) == [record]


@pytest.mark.parametrize(
    ("name", "arguments", "error"),
    [
        ("check_data_quality", WINDOW | {"tenant_id": "fleetco"}, "extra_forbidden"),
        ("run_sql", {"sql": "SELECT 1"}, "unknown tool"),
        ("get_metric_history", WINDOW | {"metric_id": "nope"}, "unknown metric"),
        ("check_data_quality", {"start": "2020-01-01", "end": "2026-01-01"}, "longer than"),
        ("check_data_quality", {"start": "yesterday"}, "invalid arguments"),
    ],
)
def test_bad_calls_are_recorded_as_errors_and_not_retried(open_case, name, arguments, error):
    record = call_tool(open_case("retailco", Scenario.failed_job), 1, name, arguments, 2)
    assert record.status == "error" and error in record.error
    assert record.attempts == 1 and record.rows == []


def test_missing_logs_are_recorded_as_empty_not_as_an_error(open_case):
    record = call_tool(
        open_case("retailco", Scenario.failed_job), 1, "get_pipeline_logs", {"run_id": "none"}, 2
    )
    assert (record.status, record.error, record.trusted) == ("empty", None, False)


@pytest.mark.parametrize(("failures", "status", "attempts"), [(1, "ok", 2), (99, "error", 3)])
def test_temporary_failures_are_retried_up_to_the_limit(open_case, monkeypatch, failures, status, attempts):
    ctx = open_case("retailco", Scenario.failed_job)
    original, calls = TenantConnector.reconciliation, []

    def flaky(self, *args):
        calls.append(args)
        if len(calls) <= failures:
            raise OperationalError("SELECT secret_sql", {}, Exception("host db.internal"))
        return original(self, *args)

    monkeypatch.setattr(TenantConnector, "reconciliation", flaky)
    monkeypatch.setattr(tools, "RETRY_DELAY_SECONDS", 0)
    record = call_tool(ctx, 1, "check_data_quality", WINDOW, 2)
    assert (record.status, record.attempts, len(calls)) == (status, attempts, attempts)
    assert "secret_sql" not in json.dumps(record.model_dump(mode="json"))


def test_repeating_a_step_returns_the_first_record_without_running_again(open_case, monkeypatch):
    ctx = open_case("retailco", Scenario.failed_job)
    first = call_tool(ctx, 1, "check_data_quality", WINDOW, 2)
    monkeypatch.setattr(TenantConnector, "reconciliation", lambda *_: pytest.fail("ran twice"))
    assert call_tool(ctx, 1, "check_data_quality", WINDOW, 2) == first
