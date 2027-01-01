"""Where LangGraph saves its progress, so an investigation survives a restart."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from sqlalchemy.engine import make_url

from resolveai import settings

SCHEMA = "agent_state"


class AlreadyRunning(RuntimeError):
    pass


def _connect(url: str) -> psycopg.Connection:
    # LangGraph's own SQL uses unqualified table names, so search_path chooses the schema.
    return psycopg.connect(
        url, autocommit=True, prepare_threshold=0, row_factory=dict_row, options=f"-c search_path={SCHEMA}"
    )


def create_checkpoint_tables(owner_url: str) -> None:
    """LangGraph ships its own table definitions, so they are not in our migrations."""
    with _connect(owner_url) as conn:
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        PostgresSaver(conn).setup()
        conn.execute(f"GRANT USAGE ON SCHEMA {SCHEMA} TO resolveai_app")
        conn.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {SCHEMA} TO resolveai_app"
        )


@contextmanager
def incident_lock(incident_id: uuid.UUID) -> Iterator[psycopg.Connection]:
    """One worker per incident, for investigations and repairs alike.

    The advisory lock belongs to the connection. If the process dies, PostgreSQL
    releases it, so interrupted work can be resumed straight away.
    """
    url = make_url(settings.require_env("DATABASE_URL")).set(drivername="postgresql")
    with _connect(url.render_as_string(hide_password=False)) as conn:
        row = conn.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS locked", (str(incident_id),)
        ).fetchone()
        if not row["locked"]:
            raise AlreadyRunning(str(incident_id))
        yield conn


@contextmanager
def exclusive_saver(incident_id: uuid.UUID) -> Iterator[PostgresSaver]:
    with incident_lock(incident_id) as conn:
        yield PostgresSaver(conn)
