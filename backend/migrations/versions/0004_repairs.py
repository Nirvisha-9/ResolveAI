"""repair actions, approvals and the audit log"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TIMESTAMP = sa.DateTime(timezone=True)
OLD_STATES = "'detected', 'investigating', 'diagnosed', 'escalated', 'resolved'"
NEW_STATES = OLD_STATES + ", 'awaiting_approval', 'remediating', 'verifying'"
STATUSES = "'proposed', 'approved', 'succeeded', 'failed', 'rejected', 'expired', 'superseded'"


def set_states(states: str) -> None:
    op.execute("ALTER TABLE platform.incidents DROP CONSTRAINT ck_incidents_state")
    op.execute(
        f"ALTER TABLE platform.incidents ADD CONSTRAINT ck_incidents_state CHECK (state IN ({states}))"
    )


def upgrade() -> None:
    set_states(NEW_STATES)
    op.create_table(
        "actions",
        sa.Column("action_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("investigation_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(40), nullable=False),
        sa.Column("parameters", JSONB(), nullable=False),
        sa.Column("preview", JSONB(), nullable=False),
        sa.Column("parameter_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("result", sa.String(500)),
        sa.Column("proposed_by", sa.String(100), nullable=False),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.Column("expires_at", TIMESTAMP, nullable=False),
        sa.PrimaryKeyConstraint("action_id", name="pk_actions"),
        sa.ForeignKeyConstraint(["incident_id"], ["platform.incidents.incident_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["investigation_id"], ["platform.diagnoses.investigation_id"], ondelete="CASCADE"
        ),
        sa.CheckConstraint(f"status IN ({STATUSES})", name=op.f("ck_actions_status")),
        schema="platform",
    )
    op.create_index(
        "uq_actions_one_active_per_incident",
        "actions",
        ["incident_id"],
        unique=True,
        schema="platform",
        postgresql_where=sa.text("status IN ('proposed', 'approved')"),
    )
    op.create_table(
        "approvals",
        # action_id alone is the key: an action is decided once.
        sa.Column("action_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.Column("parameter_hash", sa.String(64), nullable=False),
        sa.Column("reviewer", sa.String(100), nullable=False),
        sa.Column("decision", sa.String(10), nullable=False),
        sa.Column("decided_at", TIMESTAMP, nullable=False),
        sa.PrimaryKeyConstraint("action_id", name="pk_approvals"),
        sa.ForeignKeyConstraint(["action_id"], ["platform.actions.action_id"], ondelete="CASCADE"),
        sa.CheckConstraint("decision IN ('approved', 'rejected')", name=op.f("ck_approvals_decision")),
        schema="platform",
    )
    op.create_table(
        "audit_log",
        sa.Column("entry_id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.Column("at", TIMESTAMP, server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("event", sa.String(40), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("action_id", sa.Uuid()),
        sa.Column("detail", sa.String(500)),
        sa.PrimaryKeyConstraint("entry_id", name="pk_audit_log"),
        schema="platform",
    )
    for table, grants in (
        ("actions", "SELECT, INSERT, UPDATE (status, result)"),  # what was proposed can never change
        ("approvals", "SELECT, INSERT"),
        ("audit_log", "SELECT, INSERT"),
    ):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_only ON platform.{table}"
            " USING (tenant_id = current_setting('resolveai.tenant_id', true))"
        )
        op.execute(f"GRANT {grants} ON platform.{table} TO resolveai_app")


def downgrade() -> None:
    for table in ("audit_log", "approvals", "actions"):
        op.drop_table(table, schema="platform")
    # The older version has no such states. A person has to look at these again.
    op.execute(
        "UPDATE platform.incidents SET state = 'escalated'"
        " WHERE state IN ('awaiting_approval', 'remediating', 'verifying')"
    )
    set_states(OLD_STATES)
