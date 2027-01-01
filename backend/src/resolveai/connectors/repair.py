"""The only code that writes to a customer's database.

It uses a separate login that may add and remove rows in one reporting table
and nothing else. Like the read connector, it accepts no SQL: the statements are
reviewed files in tenants/<id>/repairs/.
"""

import uuid
from datetime import date, datetime

from pydantic import BaseModel
from sqlalchemy import Connection, create_engine, text

from resolveai import settings
from resolveai.connectors.contracts import PipelineRun, ReconciliationRow
from resolveai.tenants import Tenant

STATEMENT_TIMEOUT_MS = 30_000


class RepairRefused(RuntimeError):
    """The repair was rolled back. Nothing changed."""


class DayChange(BaseModel):
    before: ReconciliationRow
    after: ReconciliationRow
    rows_deleted: int
    rows_inserted: int


def is_clean(row: ReconciliationRow) -> bool:
    return row.source_rows == row.loaded_rows == row.distinct_keys and not row.missing_required


class RepairConnector:
    def __init__(self, tenant: Tenant):
        self.tenant = tenant
        self._folder = settings.tenants_dir() / tenant.tenant_id
        self._engine = create_engine(
            settings.require_env(tenant.repair_url_env),
            # One snapshot for the whole repair: a load that writes the same rows
            # meanwhile causes an error instead of a mixed result.
            isolation_level="REPEATABLE READ",
            connect_args={
                "connect_timeout": 5,
                "options": f"-c statement_timeout={STATEMENT_TIMEOUT_MS} -c lock_timeout=5000",
            },
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._engine.dispose()

    def preview(self, days: list[date], as_of: datetime) -> list[DayChange]:
        """Performs the real repair, measures the result, and rolls it back."""
        with self._engine.connect() as conn, conn.begin() as transaction:
            changes = self._reload(conn, uuid.uuid4(), days, as_of)
            transaction.rollback()
        return changes or []

    def apply(
        self, action_id: uuid.UUID, days: list[date], as_of: datetime, approved: list[DayChange]
    ) -> bool:
        """All days or none. Returns False if this action was already applied earlier."""
        with self._engine.begin() as conn:  # any exception rolls everything back
            changes = self._reload(conn, action_id, days, as_of)
            if changes is None:
                return False
            if [c.before for c in changes] != [c.before for c in approved]:
                raise RepairRefused("the data changed after the preview")
            if not all(is_clean(c.after) for c in changes):
                raise RepairRefused("the repaired data still does not match the source")
        return True

    def _reload(
        self, conn: Connection, action_id: uuid.UUID, days: list[date], as_of: datetime
    ) -> list[DayChange] | None:
        repair_no = self._execute(conn, "repairs/claim", action_id=action_id, loaded_at=as_of).scalar()
        if repair_no is None:
            return None
        changes = []
        for day in days:
            window = {"start_day": day, "end_day": day}
            runs = self._execute(conn, "queries/pipeline_runs", as_of=as_of, **window).mappings()
            if any(PipelineRun.model_validate(dict(r)).status == "running" for r in runs):
                raise RepairRefused(f"a load is still running for {day}")
            before = self._reconcile(conn, window)
            deleted = self._execute(conn, "repairs/delete_day", day=day).rowcount
            inserted = self._execute(
                conn, "repairs/insert_day", day=day, repair_no=repair_no, loaded_at=as_of
            ).rowcount
            changes.append(
                DayChange(
                    before=before,
                    after=self._reconcile(conn, window),
                    rows_deleted=deleted,
                    rows_inserted=inserted,
                )
            )
        return changes

    def _reconcile(self, conn: Connection, window: dict) -> ReconciliationRow:
        row = self._execute(conn, "queries/reconciliation", **window).mappings().one()
        return ReconciliationRow.model_validate(dict(row))

    def _execute(self, conn: Connection, name: str, **params):
        statement = text((self._folder / f"{name}.sql").read_text())
        if ":tz" in statement.text:
            params["tz"] = self.tenant.timezone
        return conn.execute(statement, params)
