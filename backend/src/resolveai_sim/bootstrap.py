"""Creates database roles, schemas and grants. Safe to run repeatedly."""

from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import make_url

from resolveai.agent.checkpoints import create_checkpoint_tables
from resolveai.settings import REPO_ROOT, require_env
from resolveai_sim.worlds import WORLDS

DDL = Path(__file__).parent / "ddl"

# role -> env var holding its connection string
ROLES = {
    "resolveai_app": "DATABASE_URL",
    "resolveai_eval": "EVAL_DATABASE_URL",
    "retailco_reader": "RETAILCO_READER_URL",
    "fleetco_reader": "FLEETCO_READER_URL",
    "retailco_repair": "RETAILCO_REPAIR_URL",
    "fleetco_repair": "FLEETCO_REPAIR_URL",
}


def plain_url(url: str) -> str:
    """SQLAlchemy URL to the form psycopg accepts."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


def create_roles(cursor) -> None:
    for role, variable in ROLES.items():
        url = make_url(require_env(variable))
        if url.username != role:
            raise RuntimeError(f"{variable} must connect as {role}")
        if not url.password:
            raise RuntimeError(f"{variable} has no password")
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
        verb = "ALTER" if cursor.fetchone() else "CREATE"
        cursor.execute(
            sql.SQL(
                verb + " ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD {}"
            ).format(sql.Identifier(role), sql.Literal(url.password))
        )


def create_tenant_schema(cursor, tenant_id: str) -> None:
    cursor.execute((DDL / f"{tenant_id}.sql").read_text())
    schema, reader = sql.Identifier(tenant_id), sql.Identifier(f"{tenant_id}_reader")
    cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema, reader))
    cursor.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(schema, reader))
    repair = sql.Identifier(f"{tenant_id}_repair")
    reporting = sql.Identifier(WORLDS[tenant_id].reporting_table)
    for grant in (
        "GRANT USAGE ON SCHEMA {schema} TO {repair}",
        "GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {repair}",
        "GRANT INSERT, DELETE ON {schema}.{reporting} TO {repair}",
        "GRANT INSERT ON {schema}.resolveai_repairs TO {repair}",
    ):
        cursor.execute(sql.SQL(grant).format(schema=schema, repair=repair, reporting=reporting))


def setup() -> None:
    with psycopg.connect(plain_url(require_env("OWNER_DATABASE_URL"))) as conn, conn.cursor() as cursor:
        create_roles(cursor)
        cursor.execute((DDL / "eval_private.sql").read_text())
        for tenant_id in WORLDS:
            create_tenant_schema(cursor, tenant_id)
    command.upgrade(Config(REPO_ROOT / "backend" / "alembic.ini"), "head")
    create_checkpoint_tables(plain_url(require_env("OWNER_DATABASE_URL")))
