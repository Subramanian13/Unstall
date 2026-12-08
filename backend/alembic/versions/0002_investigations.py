"""Persist tenant-scoped investigation projections."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "investigations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reference_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("settings", postgresql.JSONB(), nullable=False),
        sa.Column("initial_state", postgresql.JSONB(), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(), nullable=False),
        sa.Column("trace", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_investigations")),
        sa.UniqueConstraint("thread_id", name=op.f("uq_investigations_thread_id")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["agencies.id"], name=op.f("fk_investigations_tenant_id_agencies"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "job_id"], ["jobs.tenant_id", "jobs.id"],
            name=op.f("fk_investigations_tenant_id_job_id_jobs"),
        ),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'partial', 'recoverable_failure', 'failed')",
            name=op.f("ck_investigations_status"),
        ),
    )
    op.create_index(op.f("ix_investigations_tenant_id_created_at_id"), "investigations", ["tenant_id", "created_at", "id"])
    op.create_index(op.f("ix_investigations_tenant_id_job_id"), "investigations", ["tenant_id", "job_id"])


def downgrade():
    op.drop_table("investigations")
