"""Store immutable recovery plan versions, action bindings, and approval history."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _common():
    return (
        sa.Column("id", sa.Uuid(), nullable=False, primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("agencies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def _ref(table, column):
    return sa.ForeignKeyConstraint(["tenant_id", column], [f"{table}.tenant_id", f"{table}.id"])


def upgrade():
    op.create_unique_constraint(op.f("uq_investigations_tenant_id_id_job_id"), "investigations",
                                ["tenant_id", "id", "job_id"])
    op.create_table(
        "recovery_plans", *_common(),
        sa.Column("investigation_id", sa.Uuid(), nullable=False), sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False), sa.Column("status", sa.String(32), nullable=False),
        sa.Column("requesting_actor", sa.String(160), nullable=False),
        sa.UniqueConstraint("tenant_id", "id"), _ref("jobs", "job_id"),
        sa.ForeignKeyConstraint(["tenant_id", "investigation_id", "job_id"],
                                ["investigations.tenant_id", "investigations.id", "investigations.job_id"]),
        sa.CheckConstraint("version > 0", name="version_positive"),
        sa.CheckConstraint("status IN ('draft','validation_failed','awaiting_approval','partially_approved',"
                           "'ready_for_execution','rejected','expired','superseded','cancelled')", name="status"),
    )
    op.create_index(op.f("ix_recovery_plans_tenant_id_investigation_id"), "recovery_plans",
                    ["tenant_id", "investigation_id"])
    op.create_table(
        "recovery_plan_versions", *_common(),
        sa.Column("plan_id", sa.Uuid(), nullable=False), sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("document", postgresql.JSONB(), nullable=False), _ref("recovery_plans", "plan_id"),
        sa.UniqueConstraint("tenant_id", "id"), sa.UniqueConstraint("tenant_id", "plan_id", "number"),
        sa.UniqueConstraint("tenant_id", "id", "plan_id"), sa.CheckConstraint("number > 0", name="number_positive"),
    )
    op.create_table(
        "recovery_actions", *_common(),
        sa.Column("version_id", sa.Uuid(), nullable=False), sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False), sa.Column("document", postgresql.JSONB(), nullable=False),
        _ref("recovery_plan_versions", "version_id"), sa.UniqueConstraint("tenant_id", "id"),
        sa.UniqueConstraint("tenant_id", "version_id", "id", "payload_hash"),
        sa.UniqueConstraint("tenant_id", "version_id", "fingerprint"),
    )
    op.create_table(
        "recovery_approvals", *_common(),
        sa.Column("plan_id", sa.Uuid(), nullable=False), sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("action_id", sa.Uuid(), nullable=False), sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("action_type", sa.String(32), nullable=False), sa.Column("intended_recipient", sa.String(254)),
        sa.Column("requesting_actor", sa.String(160), nullable=False), sa.Column("deciding_actor", sa.String(160)),
        sa.Column("decided_at", sa.DateTime(timezone=True)), sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False), sa.UniqueConstraint("tenant_id", "action_id"),
        sa.ForeignKeyConstraint(["tenant_id", "version_id", "plan_id"],
                                ["recovery_plan_versions.tenant_id", "recovery_plan_versions.id",
                                 "recovery_plan_versions.plan_id"]),
        sa.ForeignKeyConstraint(["tenant_id", "version_id", "action_id", "payload_hash"],
                                ["recovery_actions.tenant_id", "recovery_actions.version_id", "recovery_actions.id",
                                 "recovery_actions.payload_hash"]),
        sa.CheckConstraint("status IN ('pending','approved','rejected','expired','revoked','superseded','consumed')",
                           name="status"),
    )
    op.create_index(op.f("ix_recovery_approvals_tenant_id_plan_id_version_id"), "recovery_approvals",
                    ["tenant_id", "plan_id", "version_id"])
    op.create_table(
        "recovery_audit_events", *_common(),
        sa.Column("plan_id", sa.Uuid(), nullable=False), sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(160), nullable=False), sa.Column("event", sa.String(40), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False), _ref("recovery_plans", "plan_id"),
    )
    op.create_index(op.f("ix_recovery_audit_events_tenant_id_plan_id_created_at"), "recovery_audit_events",
                    ["tenant_id", "plan_id", "created_at"])


def downgrade():
    for table in ("recovery_audit_events", "recovery_approvals", "recovery_actions",
                  "recovery_plan_versions", "recovery_plans"):
        op.drop_table(table)
    op.drop_constraint(op.f("uq_investigations_tenant_id_id_job_id"), "investigations", type_="unique")
