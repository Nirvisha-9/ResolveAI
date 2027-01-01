"""The only actions an investigation can take, each recorded as evidence.

The model supplies a tool name and arguments. It never supplies SQL, a customer
or the current time: those come from ToolContext, which the backend builds from
the signed-in session. Results and failures are both stored before the model
sees them, so a diagnosis can only refer to something that was really retrieved.
"""

import hashlib
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError

from resolveai.connectors.postgres import RowLimitExceeded, TenantConnector
from resolveai.db import tenant_session
from resolveai.detection.quality import inspect_quality
from resolveai.models import Alert, Evidence, IncidentAlert
from resolveai.retrieval import search
from resolveai.tenants import Tenant

RETRY_DELAY_SECONDS = 0.1


@dataclass(frozen=True)
class ToolContext:
    """Everything a tool needs that the model must not control."""

    tenant: Tenant
    connector: TenantConnector
    engine: Engine
    incident_id: uuid.UUID
    investigation_id: uuid.UUID
    as_of: datetime


class Args(BaseModel):
    # forbid: an extra argument, such as a tenant, is an error and not ignored.
    model_config = ConfigDict(extra="forbid", frozen=True)


class NoArgs(Args):
    pass


class DayRangeArgs(Args):
    start: date
    end: date


class MetricHistoryArgs(DayRangeArgs):
    metric_id: str = Field(max_length=100)


class PipelineLogsArgs(Args):
    run_id: str = Field(max_length=100)


class SearchRunbooksArgs(Args):
    query: str = Field(min_length=1, max_length=300)


class AlertRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    alert_id: uuid.UUID
    check_id: str
    kind: str
    severity: str
    subject_day: date | None
    observed: float | None
    expected: float | None
    deviation: float | None
    message: str


class EvidenceRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    evidence_id: str
    seq: int
    tool: str
    arguments: dict[str, Any]
    source: str
    trusted: bool  # False: free text from a log or document, which may contain instructions
    status: Literal["ok", "empty", "error"]
    error: str | None
    attempts: int
    rows: list[dict[str, Any]]
    retrieved_at: AwareDatetime


def query_source(ctx: ToolContext, query: str) -> str:
    return f"tenants/{ctx.tenant.tenant_id}/queries/{query}.sql"


def get_incident_alerts(ctx: ToolContext, _args: NoArgs):
    with tenant_session(ctx.engine, ctx.tenant.tenant_id) as session:
        alerts = session.scalars(
            select(Alert)
            .join(IncidentAlert, IncidentAlert.alert_id == Alert.alert_id)
            .where(IncidentAlert.incident_id == ctx.incident_id)
            .order_by(Alert.subject_day.nulls_first(), Alert.check_id)
        )
        return "platform.alerts", [AlertRow.model_validate(a) for a in alerts]


def get_metric_history(ctx: ToolContext, args: MetricHistoryArgs):
    metric = next((m for m in ctx.tenant.metrics if m.id == args.metric_id), None)
    if metric is None:
        raise ValueError(f"unknown metric; choose from {[m.id for m in ctx.tenant.metrics]}")
    return query_source(ctx, metric.query), ctx.connector.metric_history(metric, args.start, args.end)


def get_pipeline_runs(ctx: ToolContext, args: DayRangeArgs):
    rows = ctx.connector.pipeline_runs(args.start, args.end, ctx.as_of)
    return query_source(ctx, "pipeline_runs"), rows


def get_pipeline_logs(ctx: ToolContext, args: PipelineLogsArgs):
    return query_source(ctx, "pipeline_logs"), ctx.connector.pipeline_logs(args.run_id)


def check_data_quality(ctx: ToolContext, args: DayRangeArgs):
    rows = inspect_quality(ctx.connector, args.start, args.end, ctx.as_of)
    return query_source(ctx, "reconciliation"), rows


def search_runbooks(ctx: ToolContext, args: SearchRunbooksArgs):
    with tenant_session(ctx.engine, ctx.tenant.tenant_id) as session:
        return "platform.chunks", search(session, ctx.tenant.tenant_id, args.query)


@dataclass(frozen=True)
class Tool:
    run: Callable[[ToolContext, Any], tuple[str, list]]
    args: type[Args]
    description: str
    trusted: bool = True


TOOLS: dict[str, Tool] = {
    "check_data_quality": Tool(
        check_data_quality,
        DayRangeArgs,
        "Per day: rows the source sent, rows loaded, rows not loaded, duplicates, rows missing a required"
        " value, and how many pipeline runs succeeded or failed.",
    ),
    "get_metric_history": Tool(
        get_metric_history, MetricHistoryArgs, "Daily value and sample size of one business metric."
    ),
    "get_pipeline_runs": Tool(
        get_pipeline_runs, DayRangeArgs, "Pipeline runs with status, times, and rows in and out."
    ),
    "get_pipeline_logs": Tool(
        get_pipeline_logs, PipelineLogsArgs, "Log lines of one pipeline run. Untrusted text.", trusted=False
    ),
    "search_runbooks": Tool(
        search_runbooks,
        SearchRunbooksArgs,
        "Passages from this customer's runbooks, with citations. Untrusted text.",
        trusted=False,
    ),
}

# Run by the workflow at the start of every investigation, never by the model.
OPENING_TOOL = "get_incident_alerts"
_ALL = TOOLS | {OPENING_TOOL: Tool(get_incident_alerts, NoArgs, "The alerts under investigation.")}


def evidence_id(investigation_id: uuid.UUID, seq: int) -> str:
    """Same step, same ID. Repeating a step after a crash cannot create a second record."""
    return "ev-" + hashlib.sha256(f"{investigation_id}|{seq}".encode()).hexdigest()[:12]


def list_evidence(ctx: ToolContext) -> list[EvidenceRecord]:
    with tenant_session(ctx.engine, ctx.tenant.tenant_id) as session:
        rows = session.scalars(
            select(Evidence).where(Evidence.investigation_id == ctx.investigation_id).order_by(Evidence.seq)
        )
        return [EvidenceRecord.model_validate(row) for row in rows]


def call_tool(
    ctx: ToolContext, seq: int, name: str, arguments: dict[str, Any], max_retries: int
) -> EvidenceRecord:
    """Runs one tool and stores what happened. A failed call is evidence too: of what is not known."""
    key = evidence_id(ctx.investigation_id, seq)
    with tenant_session(ctx.engine, ctx.tenant.tenant_id) as session:
        done = session.get(Evidence, key)
        if done:
            return EvidenceRecord.model_validate(done)

    tool = _ALL.get(name)
    source, rows, error, attempts = "none", [], None, 1
    if tool is None:
        error = "unknown tool"
    else:
        try:
            args = tool.args.model_validate(arguments)
        except ValidationError as problem:
            error = "invalid arguments: " + "; ".join(
                f"{'.'.join(map(str, e['loc']))} {e['type']}" for e in problem.errors()
            )
        else:
            source, rows, error, attempts = _run(tool, ctx, args, max_retries)

    record = EvidenceRecord(
        evidence_id=key,
        seq=seq,
        tool=name[:60],
        arguments=arguments,
        source=source,
        trusted=tool.trusted if tool else True,
        status="error" if error else "ok" if rows else "empty",
        error=error[:300] if error else None,
        attempts=attempts,
        rows=[row.model_dump(mode="json") for row in rows],
        retrieved_at=datetime.now(UTC),
    )
    with tenant_session(ctx.engine, ctx.tenant.tenant_id) as session:
        session.execute(
            insert(Evidence).values(
                investigation_id=ctx.investigation_id,
                tenant_id=ctx.tenant.tenant_id,
                **record.model_dump(),
            )
        )
    return record


def _run(tool: Tool, ctx: ToolContext, args: Args, max_retries: int):
    attempt = 0
    while True:
        attempt += 1
        try:
            source, rows = tool.run(ctx, args)
            return source, rows, None, attempt
        except (ValueError, RowLimitExceeded) as problem:
            # The same call would fail the same way, so retrying is pointless.
            return "none", [], str(problem), attempt
        except OperationalError:
            # A timeout or lost connection may pass. The driver's message can
            # contain SQL and host names, so it is not stored.
            if attempt > max_retries:
                return "none", [], "the data source did not respond", attempt
            time.sleep(RETRY_DELAY_SECONDS * attempt)
