"""runbook documents and searchable chunks"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "documents",
        sa.Column("document_id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.Column("path", sa.String(200), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("document_id", name="pk_documents"),
        sa.UniqueConstraint("tenant_id", "path", name="uq_documents_tenant_id_path"),
        # Lets chunks prove that they belong to the same tenant as their document.
        sa.UniqueConstraint("document_id", "tenant_id", name="uq_documents_document_id_tenant_id"),
        schema="platform",
    )
    op.create_table(
        "chunks",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.String(31), nullable=False),
        sa.Column("section", sa.String(200), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(512), nullable=False),
        sa.PrimaryKeyConstraint("document_id", "position", name="pk_chunks"),
        sa.ForeignKeyConstraint(
            ["document_id", "tenant_id"],
            ["platform.documents.document_id", "platform.documents.tenant_id"],
            ondelete="CASCADE",
        ),
        schema="platform",
    )
    for table in ("documents", "chunks"):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_only ON platform.{table}"
            " USING (tenant_id = current_setting('resolveai.tenant_id', true))"
        )
        op.execute(f"GRANT SELECT, INSERT, DELETE ON platform.{table} TO resolveai_app")


def downgrade() -> None:
    op.drop_table("chunks", schema="platform")
    op.drop_table("documents", schema="platform")
