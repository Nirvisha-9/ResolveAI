"""alerts table and application grants"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "alerts",
        sa.Column("alert_id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("check_id", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("subject_day", sa.Date()),
        sa.Column("observed", sa.Float()),
        sa.Column("expected", sa.Float()),
        sa.Column("deviation", sa.Float()),
        sa.Column("message", sa.String(500), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("times_seen", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.PrimaryKeyConstraint("alert_id", name="pk_alerts"),
        sa.UniqueConstraint("tenant_id", "fingerprint", name="uq_alerts_tenant_id_fingerprint"),
        sa.CheckConstraint("severity IN ('warning', 'critical')", name=op.f("ck_alerts_severity")),
        schema="platform",
    )
    op.execute("GRANT USAGE ON SCHEMA platform TO resolveai_app")
    # No DELETE: the application has no reason to erase alerts.
    op.execute("GRANT SELECT, INSERT, UPDATE ON platform.alerts TO resolveai_app")


def downgrade() -> None:
    op.drop_table("alerts", schema="platform")
