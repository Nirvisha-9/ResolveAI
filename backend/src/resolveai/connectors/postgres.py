"""Read-only access to one customer's database through approved query files.

There is no method that accepts SQL text. Callers pick a method and typed
arguments; the SQL comes from tenants/<id>/queries/. Three independent layers
keep reads safe:
  1. only reviewed query files run, with bound parameters
  2. every transaction is READ ONLY with a statement timeout
  3. the database role can SELECT from this customer's schema and nothing else
Layer 3 holds even if this file has a bug.
"""

from datetime import date, datetime
from pathlib import Path

from sqlalchemy import Engine, create_engine, text

from resolveai import settings
from resolveai.connectors.contracts import (
    FreshnessRow,
    LogLine,
    MetricPoint,
    PipelineRun,
    ReconciliationRow,
    Row,
)
from resolveai.tenants import Metric, Tenant

MAX_ROWS = 500
MAX_RANGE_DAYS = 120
STATEMENT_TIMEOUT_MS = 5_000


class RowLimitExceeded(RuntimeError):
    pass


class TenantConnector:
    def __init__(self, tenant: Tenant, *, timeout_ms: int = STATEMENT_TIMEOUT_MS):
        self.tenant = tenant
        self._queries: Path = settings.tenants_dir() / tenant.tenant_id / "queries"
        self._engine: Engine = create_engine(
            settings.require_env(tenant.reader_url_env),
            pool_pre_ping=True,
            connect_args={
                "connect_timeout": 5,
                "options": f"-c default_transaction_read_only=on -c statement_timeout={int(timeout_ms)}",
            },
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self) -> None:
        self._engine.dispose()

    def metric_history(self, metric: Metric, start: date, end: date) -> list[MetricPoint]:
        return self._run(metric.query, MetricPoint, **self._range(start, end))

    def freshness(self, as_of: datetime) -> FreshnessRow:
        return self._run("freshness", FreshnessRow, as_of=as_of)[0]

    def reconciliation(self, start: date, end: date) -> list[ReconciliationRow]:
        return self._run("reconciliation", ReconciliationRow, **self._range(start, end))

    def pipeline_runs(self, start: date, end: date, as_of: datetime) -> list[PipelineRun]:
        return self._run("pipeline_runs", PipelineRun, as_of=as_of, **self._range(start, end))

    def pipeline_logs(self, run_id: str) -> list[LogLine]:
        return self._run("pipeline_logs", LogLine, run_id=run_id)

    @staticmethod
    def _range(start: date, end: date) -> dict:
        if end < start:
            raise ValueError("end is before start")
        if (end - start).days >= MAX_RANGE_DAYS:
            raise ValueError(f"range is longer than {MAX_RANGE_DAYS} days")
        return {"start_day": start, "end_day": end}

    def _run[R: Row](self, query: str, contract: type[R], **params) -> list[R]:
        statement = text((self._queries / f"{query}.sql").read_text())
        # Only pass timezone to queries that ask for it.
        if ":tz" in statement.text:
            params["tz"] = self.tenant.timezone
        with self._engine.connect() as conn:
            rows = conn.execute(statement, params).mappings().fetchmany(MAX_ROWS + 1)
        if len(rows) > MAX_ROWS:
            # A silently truncated result would become wrong evidence.
            raise RowLimitExceeded(f"{query} returned more than {MAX_ROWS} rows")
        return [contract.model_validate(dict(row)) for row in rows]
