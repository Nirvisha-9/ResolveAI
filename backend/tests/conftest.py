"""Tests run against real PostgreSQL in a separate database, so demo data is never touched."""

import os
from datetime import UTC, datetime

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import make_url

from resolveai import settings  # noqa: F401 - loads .env before we rewrite the URLs
from resolveai.agent.service import _unfinished_or_new
from resolveai.connectors.postgres import TenantConnector
from resolveai.db import app_engine, tenant_session
from resolveai.detection.service import detect
from resolveai.incidents import record_detection
from resolveai.llm.mock import MockProvider
from resolveai.retrieval import index_runbooks, read_runbooks
from resolveai.tenants import load_tenant
from resolveai.tools import ToolContext
from resolveai_sim import bootstrap, builder

# Override the name to run parts of the suite at the same time, one database each.
TEST_DB = os.environ.get("RESOLVEAI_TEST_DB", "resolveai_test")
if not TEST_DB.startswith("resolveai_test"):
    raise RuntimeError("RESOLVEAI_TEST_DB must start with resolveai_test, because it gets dropped")
AS_OF = datetime(2026, 6, 30, 12, tzinfo=UTC)
URL_VARS = ("OWNER_DATABASE_URL", *bootstrap.ROLES.values())


def create_test_database():
    owner = make_url(settings.require_env("OWNER_DATABASE_URL"))
    with psycopg.connect(bootstrap.plain_url(str_url(owner)), autocommit=True) as conn:
        # Roles and templates are shared by the whole server, so parallel runs set up one at a time.
        conn.execute("SELECT pg_advisory_lock(727001)")
        name = sql.Identifier(TEST_DB)
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(name))
        for variable in URL_VARS:
            os.environ[variable] = str_url(make_url(settings.require_env(variable)).set(database=TEST_DB))
        bootstrap.setup()


@pytest.fixture(scope="session")
def database():
    create_test_database()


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


@pytest.fixture
def app(database):
    """Engine for ResolveAI's own tables, using the application login."""
    engine = app_engine()
    yield engine
    engine.dispose()


@pytest.fixture
def run_detection(app):
    """Detection as the CLI runs it. Returns the open incident's ID."""

    def _run(tenant_id, as_of=AS_OF):
        tenant = load_tenant(tenant_id)
        with TenantConnector(tenant) as connector:
            result = detect(tenant, connector, as_of)
        with tenant_session(app, tenant_id) as session:
            return record_detection(session, result)

    return _run


@pytest.fixture
def open_case(load_scenario, run_detection, app):
    """Scenario, detection and an investigation row, without running the agent. Yields a ToolContext."""
    connectors = []

    def _open(tenant_id, scenario, **kwargs):
        load_scenario(tenant_id, scenario, **kwargs)
        incident_id = run_detection(tenant_id)
        tenant = load_tenant(tenant_id)
        run = _unfinished_or_new(app, tenant, incident_id, MockProvider())
        connectors.append(TenantConnector(tenant))
        return ToolContext(tenant, connectors[-1], app, incident_id, run.investigation_id, AS_OF)

    yield _open
    for connector in connectors:
        connector.close()


@pytest.fixture
def index(app):
    def _index(tenant_id, extra=None):
        with tenant_session(app, tenant_id) as session:
            return index_runbooks(session, tenant_id, read_runbooks(tenant_id) | (extra or {}))

    return _index
