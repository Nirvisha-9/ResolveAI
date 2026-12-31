from alembic import context
from sqlalchemy import create_engine, text

from resolveai.models import SCHEMA, Base
from resolveai.settings import require_env


def include_name(name, type_, _parents):
    # Migrations manage only our schema, never a customer's.
    return name == SCHEMA if type_ == "schema" else True


engine = create_engine(require_env("OWNER_DATABASE_URL"))
with engine.connect() as connection:
    connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    connection.commit()
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        include_schemas=True,
        include_name=include_name,
        version_table_schema=SCHEMA,
    )
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
