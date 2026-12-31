"""Tests run against real PostgreSQL in a separate database, so demo data is never touched."""

import os
from datetime import UTC, datetime

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import make_url

from resolveai import settings  # noqa: F401 - loads .env before we rewrite the URLs
from resolveai_sim import bootstrap, builder

TEST_DB = "resolveai_test"
AS_OF = datetime(2026, 6, 30, 12, tzinfo=UTC)
URL_VARS = ("OWNER_DATABASE_URL", *bootstrap.ROLES.values())


@pytest.fixture(scope="session")
def database():
    owner = make_url(settings.require_env("OWNER_DATABASE_URL"))
    with psycopg.connect(bootstrap.plain_url(str_url(owner)), autocommit=True) as conn:
        name = sql.Identifier(TEST_DB)
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(name))
    for variable in URL_VARS:
        os.environ[variable] = str_url(make_url(settings.require_env(variable)).set(database=TEST_DB))
    bootstrap.setup()


def str_url(url) -> str:
    return url.render_as_string(hide_password=False)


@pytest.fixture
def load_scenario(database):
    def _load(tenant_id, scenario, seed=42, **kwargs):
        dataset = builder.build(tenant_id, scenario, seed, AS_OF, **kwargs)
        builder.load(os.environ["OWNER_DATABASE_URL"], dataset)
        return dataset

    return _load


@pytest.fixture
def connect(database):
    """Open a raw connection as one of the configured roles."""
    opened = []

    def _connect(variable):
        conn = psycopg.connect(bootstrap.plain_url(os.environ[variable]))
        opened.append(conn)
        return conn

    yield _connect
    for conn in opened:
        conn.close()
