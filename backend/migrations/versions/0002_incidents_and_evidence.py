"""incidents, investigations, evidence, diagnoses, and row-level security by tenant"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TIMESTAMP = sa.DateTime(timezone=True)
NEW_UUID = sa.text("gen_random_uuid()")
STATES = "'detected', 'investigating', 'diagnosed', 'escalated', 'resolved'"


def protect(table: str, grants: str) -> None:
    """Rows are visible only when the transaction has named their tenant."""
    op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_only ON platform.{table}"
        " USING (tenant_id = current_setting('resolveai.tenant_id', true))"
    )
    op.execute(f"GRANT {grants} ON platform.{table} TO resolveai_app")


def upgrade() -> None:
    op.create_table(
        "incidents",
        sa.Column("incident_id", sa.Uuid(), server_default=NEW_UUID, nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("opened_at", TIMESTAMP, nullable=False),
        sa.Column("last_detected_at", TIMESTAMP, nullable=False),
        sa.PrimaryKeyConstraint("incident_id", name="pk_incidents"),
        sa.CheckConstraint(f"state IN ({STATES})", name=op.f("ck_incidents_state")),
        sa.CheckConstraint("severity IN ('warning', 'critical')", name=op.f("ck_incidents_severity")),
        schema="platform",
    )
    op.create_index(
        "uq_incidents_one_open_per_tenant",
        "incidents",
        ["tenant_id"],
        unique=True,
        schema="platform",
        postgresql_where=sa.text("state <> 'resolved'"),
    )
    op.create_table(
        "incident_alerts",
        # alert_id alone is the key: an alert belongs to at most one incident.
        sa.Column("alert_id", sa.Uuid(), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.PrimaryKeyConstraint("alert_id", name="pk_incident_alerts"),
        sa.ForeignKeyConstraint(["alert_id"], ["platform.alerts.alert_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["incident_id"], ["platform.incidents.incident_id"], ondelete="CASCADE"),
        schema="platform",
    )
    op.create_table(
        "investigations",
        sa.Column("investigation_id", sa.Uuid(), server_default=NEW_UUID, nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.Column("incident_version", sa.Integer(), nullable=False),
        sa.Column("as_of", TIMESTAMP, nullable=False),
        sa.Column("provider", sa.String(60), nullable=False),
        sa.Column("started_at", TIMESTAMP, nullable=False),
        sa.Column("finished_at", TIMESTAMP),
        sa.PrimaryKeyConstraint("investigation_id", name="pk_investigations"),
        sa.ForeignKeyConstraint(["incident_id"], ["platform.incidents.incident_id"], ondelete="CASCADE"),
        schema="platform",
    )
    op.create_index(
        "uq_investigations_one_running_per_incident",
        "investigations",
        ["incident_id"],
        unique=True,
        schema="platform",
        postgresql_where=sa.text("finished_at IS NULL"),
    )
    op.create_table(
        "evidence",
        sa.Column("evidence_id", sa.String(20), nullable=False),
        sa.Column("investigation_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("tool", sa.String(60), nullable=False),
        sa.Column("arguments", JSONB(), nullable=False),
        sa.Column("source", sa.String(200), nullable=False),
        sa.Column("trusted", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("error", sa.String(300)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("rows", JSONB(), nullable=False),
        sa.Column("retrieved_at", TIMESTAMP, nullable=False),
        sa.PrimaryKeyConstraint("evidence_id", name="pk_evidence"),
        sa.UniqueConstraint("investigation_id", "seq", name="uq_evidence_investigation_id_seq"),
        sa.ForeignKeyConstraint(
            ["investigation_id"], ["platform.investigations.investigation_id"], ondelete="CASCADE"
        ),
        sa.CheckConstraint("status IN ('ok', 'empty', 'error')", name=op.f("ck_evidence_status")),
        schema="platform",
    )
    op.create_table(
        "diagnoses",
        sa.Column("investigation_id", sa.Uuid(), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.Column("outcome", sa.String(10), nullable=False),
        sa.Column("body", JSONB(), nullable=False),
        sa.Column("escalation_reasons", JSONB(), nullable=False),
        sa.Column("stop_reason", sa.String(40), nullable=False),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.PrimaryKeyConstraint("investigation_id", name="pk_diagnoses"),
        sa.ForeignKeyConstraint(
            ["investigation_id"], ["platform.investigations.investigation_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["incident_id"], ["platform.incidents.incident_id"], ondelete="CASCADE"),
        sa.CheckConstraint("outcome IN ('diagnosed', 'escalated')", name=op.f("ck_diagnoses_outcome")),
        schema="platform",
    )
    op.create_table(
        "diagnosis_citations",
        # The foreign key makes PostgreSQL refuse a citation of evidence that does not exist.
        sa.Column("investigation_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_id", sa.String(20), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.PrimaryKeyConstraint("investigation_id", "evidence_id", name="pk_diagnosis_citations"),
        sa.ForeignKeyConstraint(
            ["investigation_id"], ["platform.diagnoses.investigation_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["evidence_id"], ["platform.evidence.evidence_id"], ondelete="CASCADE"),
        schema="platform",
    )

    op.execute("ALTER TABLE platform.alerts ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_only ON platform.alerts"
        " USING (tenant_id = current_setting('resolveai.tenant_id', true))"
    )
    protect("incidents", "SELECT, INSERT, UPDATE")
    protect("incident_alerts", "SELECT, INSERT")
    protect("investigations", "SELECT, INSERT, UPDATE")
    # No UPDATE: once recorded, evidence and diagnoses cannot be rewritten.
    protect("evidence", "SELECT, INSERT")
    protect("diagnoses", "SELECT, INSERT")
    protect("diagnosis_citations", "SELECT, INSERT")


def downgrade() -> None:
    for table in (
        "diagnosis_citations",
        "diagnoses",
        "evidence",
        "investigations",
        "incident_alerts",
        "incidents",
    ):
        op.drop_table(table, schema="platform")
    op.execute("DROP POLICY tenant_only ON platform.alerts")
    op.execute("ALTER TABLE platform.alerts DISABLE ROW LEVEL SECURITY")
