"""Sessions on ResolveAI's own tables, always bound to one tenant.

Row-level security in PostgreSQL compares each row's tenant_id with the
transaction's resolveai.tenant_id setting. A query that forgets to filter by
tenant returns only this tenant's rows, and a transaction that never sets a
tenant sees none.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from resolveai import settings


def app_engine() -> Engine:
    return create_engine(settings.require_env("DATABASE_URL"), pool_pre_ping=True)


@contextmanager
def tenant_session(engine: Engine, tenant_id: str) -> Iterator[Session]:
    """One transaction: commits on success, rolls back on any error."""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        # "true" limits the setting to this transaction, so a pooled connection
        # cannot carry one tenant's identity into another tenant's request.
        session.execute(text("SELECT set_config('resolveai.tenant_id', :id, true)"), {"id": tenant_id})
        yield session
