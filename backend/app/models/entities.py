from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, MetaData,
    String, Text, UniqueConstraint, Uuid, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    })


class Record:
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TenantRecord(Record):
    tenant_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("agencies.id", ondelete="CASCADE"))


def tenant_key():
    return UniqueConstraint("tenant_id", "id")


def tenant_fk(table, column):
    return ForeignKeyConstraint(["tenant_id", column], [f"{table}.tenant_id", f"{table}.id"])


class Agency(Record, Base):
    __tablename__ = "agencies"

    slug: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    specialty: Mapped[str] = mapped_column(String(80))


class AgencyUser(TenantRecord, Base):
    __tablename__ = "agency_users"
    __table_args__ = (tenant_key(), UniqueConstraint("tenant_id", "email"))

    name: Mapped[str] = mapped_column(String(160))
    email: Mapped[str] = mapped_column(String(254))
    role: Mapped[str] = mapped_column(String(80))


class ClientCompany(TenantRecord, Base):
    __tablename__ = "client_companies"
    __table_args__ = (tenant_key(), UniqueConstraint("tenant_id", "name"))

    name: Mapped[str] = mapped_column(String(160))
    industry: Mapped[str] = mapped_column(String(80))


class ClientContact(TenantRecord, Base):
    __tablename__ = "client_contacts"
    __table_args__ = (
        tenant_key(), tenant_fk("client_companies", "company_id"),
        UniqueConstraint("tenant_id", "email"), Index(None, "tenant_id", "company_id"),
    )

    company_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(String(160))
    email: Mapped[str] = mapped_column(String(254))
    role: Mapped[str] = mapped_column(String(80))


class Job(TenantRecord, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        tenant_key(), tenant_fk("client_companies", "company_id"),
        tenant_fk("agency_users", "recruiter_id"), Index(None, "tenant_id", "company_id"),
        Index(None, "tenant_id", "recruiter_id"), Index(None, "tenant_id", "status", "id"),
        CheckConstraint("status IN ('open', 'paused', 'closed')", name="status"),
    )

    company_id: Mapped[UUID]
    recruiter_id: Mapped[UUID]
    title: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20))
    requirements: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Candidate(TenantRecord, Base):
    __tablename__ = "candidates"
    __table_args__ = (tenant_key(), UniqueConstraint("tenant_id", "email"))

    name: Mapped[str] = mapped_column(String(160))
    email: Mapped[str] = mapped_column(String(254))
    focus: Mapped[str] = mapped_column(String(160))


class Application(TenantRecord, Base):
    __tablename__ = "applications"
    __table_args__ = (
        tenant_key(), tenant_fk("jobs", "job_id"), tenant_fk("candidates", "candidate_id"),
        UniqueConstraint("tenant_id", "job_id", "candidate_id"),
        Index(None, "tenant_id", "candidate_id"),
    )

    job_id: Mapped[UUID]
    candidate_id: Mapped[UUID]
    stage: Mapped[str] = mapped_column(String(40))
    stage_entered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StageHistory(TenantRecord, Base):
    __tablename__ = "application_stage_history"
    __table_args__ = (
        tenant_key(), tenant_fk("applications", "application_id"),
        UniqueConstraint("tenant_id", "application_id", "created_at"),
    )

    application_id: Mapped[UUID]
    stage: Mapped[str] = mapped_column(String(40))


class Interview(TenantRecord, Base):
    __tablename__ = "interviews"
    __table_args__ = (
        tenant_key(), tenant_fk("applications", "application_id"),
        tenant_fk("agency_users", "recruiter_id"),
        Index(None, "tenant_id", "application_id"), Index(None, "tenant_id", "recruiter_id", "starts_at"),
        CheckConstraint("status IN ('pending', 'scheduled', 'completed', 'cancelled')", name="status"),
        CheckConstraint(
            "(status = 'pending' AND starts_at IS NULL AND ends_at IS NULL) OR "
            "(status <> 'pending' AND starts_at IS NOT NULL AND ends_at IS NOT NULL AND ends_at > starts_at)",
            name="time_range",
        ),
    )

    application_id: Mapped[UUID]
    recruiter_id: Mapped[UUID]
    title: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20))
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Thread(TenantRecord, Base):
    __tablename__ = "communication_threads"
    __table_args__ = (tenant_key(), tenant_fk("jobs", "job_id"), Index(None, "tenant_id", "job_id"))

    job_id: Mapped[UUID]
    subject: Mapped[str] = mapped_column(String(160))


class Message(TenantRecord, Base):
    __tablename__ = "communication_messages"
    __table_args__ = (
        tenant_key(), tenant_fk("communication_threads", "thread_id"),
        Index(None, "tenant_id", "thread_id", "created_at", "id"),
        CheckConstraint("state IN ('received', 'historical_outbound', 'draft')", name="state"),
    )

    thread_id: Mapped[UUID]
    sender: Mapped[str] = mapped_column(String(254))
    recipient: Mapped[str] = mapped_column(String(254))
    body: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(30))


class Activity(TenantRecord, Base):
    __tablename__ = "activities"
    __table_args__ = (tenant_key(), tenant_fk("jobs", "job_id"), Index(None, "tenant_id", "job_id"))

    job_id: Mapped[UUID]
    actor: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(40))
    body: Mapped[str] = mapped_column(Text)


class Task(TenantRecord, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        tenant_key(), tenant_fk("jobs", "job_id"), tenant_fk("agency_users", "assignee_id"),
        Index(None, "tenant_id", "job_id"), Index(None, "tenant_id", "assignee_id"),
        CheckConstraint("status IN ('open', 'done', 'cancelled')", name="status"),
    )

    job_id: Mapped[UUID]
    assignee_id: Mapped[UUID]
    title: Mapped[str] = mapped_column(String(160))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20))


class Policy:
    feedback_sla_hours: Mapped[int]
    escalation: Mapped[str] = mapped_column(Text)
    approval_requirements: Mapped[str] = mapped_column(Text)


class ClientPolicy(Policy, TenantRecord, Base):
    __tablename__ = "client_policies"
    __table_args__ = (
        tenant_key(), tenant_fk("client_companies", "company_id"),
        UniqueConstraint("tenant_id", "company_id"),
        CheckConstraint("feedback_sla_hours > 0", name="positive_sla"),
    )

    company_id: Mapped[UUID]


class AgencyPolicy(Policy, TenantRecord, Base):
    __tablename__ = "agency_policies"
    __table_args__ = (UniqueConstraint("tenant_id"), CheckConstraint("feedback_sla_hours > 0", name="positive_sla"))


class Playbook(TenantRecord, Base):
    __tablename__ = "recovery_playbooks"
    __table_args__ = (UniqueConstraint("tenant_id", "title"),)

    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text)


class AuditEvent(TenantRecord, Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index(None, "tenant_id", "attempt_id"),
        Index(
            "uq_audit_success_key", "tenant_id", "actor", "operation", "idempotency_key",
            unique=True, postgresql_where=text("outcome = 'succeeded'"),
        ),
        CheckConstraint(
            "outcome IN ('attempted', 'succeeded', 'replayed', 'denied', 'failed')",
            name="outcome",
        ),
    )

    attempt_id: Mapped[UUID]
    actor: Mapped[str] = mapped_column(String(160))
    operation: Mapped[str] = mapped_column(String(50))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    payload_hash: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(20))
    details: Mapped[dict] = mapped_column(JSONB)


class Investigation(TenantRecord, Base):
    __tablename__ = "investigations"
    __table_args__ = (
        tenant_fk("jobs", "job_id"), UniqueConstraint("thread_id"),
        UniqueConstraint("tenant_id", "id", "job_id"),
        Index(None, "tenant_id", "created_at", "id"), Index(None, "tenant_id", "job_id"),
        CheckConstraint(
            "status IN ('running', 'completed', 'partial', 'recoverable_failure', 'failed')",
            name="status",
        ),
    )

    job_id: Mapped[UUID]
    thread_id: Mapped[UUID]
    reference_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24))
    settings: Mapped[dict] = mapped_column(JSONB)
    initial_state: Mapped[dict] = mapped_column(JSONB)
    result: Mapped[dict] = mapped_column(JSONB)
    evidence: Mapped[list] = mapped_column(JSONB)
    trace: Mapped[list] = mapped_column(JSONB)


class RecoveryPlanRow(TenantRecord, Base):
    __tablename__ = "recovery_plans"
    __table_args__ = (
        tenant_key(), tenant_fk("jobs", "job_id"), Index(None, "tenant_id", "investigation_id"),
        ForeignKeyConstraint(
            ["tenant_id", "investigation_id", "job_id"],
            ["investigations.tenant_id", "investigations.id", "investigations.job_id"],
        ),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(
            "status IN ('draft','validation_failed','awaiting_approval','partially_approved',"
            "'ready_for_execution','rejected','expired','superseded','cancelled')",
            name="status",
        ),
    )

    investigation_id: Mapped[UUID]
    job_id: Mapped[UUID]
    version: Mapped[int]
    status: Mapped[str] = mapped_column(String(32))
    requesting_actor: Mapped[str] = mapped_column(String(160))


class RecoveryPlanVersion(TenantRecord, Base):
    __tablename__ = "recovery_plan_versions"
    __table_args__ = (
        tenant_key(), tenant_fk("recovery_plans", "plan_id"),
        UniqueConstraint("tenant_id", "plan_id", "number"),
        UniqueConstraint("tenant_id", "id", "plan_id"),
        CheckConstraint("number > 0", name="number_positive"),
    )

    plan_id: Mapped[UUID]
    number: Mapped[int]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    document: Mapped[dict] = mapped_column(JSONB)


class RecoveryActionRow(TenantRecord, Base):
    __tablename__ = "recovery_actions"
    __table_args__ = (
        tenant_key(), tenant_fk("recovery_plan_versions", "version_id"),
        UniqueConstraint("tenant_id", "version_id", "id", "payload_hash"),
        UniqueConstraint("tenant_id", "version_id", "fingerprint"),
    )

    version_id: Mapped[UUID]
    payload_hash: Mapped[str] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(64))
    document: Mapped[dict] = mapped_column(JSONB)


class RecoveryApproval(TenantRecord, Base):
    __tablename__ = "recovery_approvals"
    __table_args__ = (
        tenant_key(),
        UniqueConstraint("tenant_id", "action_id"),
        ForeignKeyConstraint(
            ["tenant_id", "version_id", "plan_id"],
            ["recovery_plan_versions.tenant_id", "recovery_plan_versions.id", "recovery_plan_versions.plan_id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "version_id", "action_id", "payload_hash"],
            ["recovery_actions.tenant_id", "recovery_actions.version_id", "recovery_actions.id", "recovery_actions.payload_hash"],
        ),
        CheckConstraint("status IN ('pending','approved','rejected','expired','revoked','superseded','consumed')",
                        name="status"),
        Index(None, "tenant_id", "plan_id", "version_id"),
    )

    plan_id: Mapped[UUID]
    version_id: Mapped[UUID]
    action_id: Mapped[UUID]
    payload_hash: Mapped[str] = mapped_column(String(64))
    action_type: Mapped[str] = mapped_column(String(32))
    intended_recipient: Mapped[str | None] = mapped_column(String(254))
    requesting_actor: Mapped[str] = mapped_column(String(160))
    deciding_actor: Mapped[str | None] = mapped_column(String(160))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))


class RecoveryAuditEvent(TenantRecord, Base):
    __tablename__ = "recovery_audit_events"
    __table_args__ = (
        tenant_fk("recovery_plans", "plan_id"), Index(None, "tenant_id", "plan_id", "created_at"),
    )

    plan_id: Mapped[UUID]
    version: Mapped[int]
    actor: Mapped[str] = mapped_column(String(160))
    event: Mapped[str] = mapped_column(String(40))
    details: Mapped[dict] = mapped_column(JSONB)


class RecoveryExecution(TenantRecord, Base):
    __tablename__ = "recovery_executions"
    __table_args__ = (
        tenant_key(), UniqueConstraint("tenant_id", "version_id"),
        UniqueConstraint("tenant_id", "id", "job_id"),
        ForeignKeyConstraint(["tenant_id", "version_id", "plan_id"],
                             ["recovery_plan_versions.tenant_id", "recovery_plan_versions.id",
                              "recovery_plan_versions.plan_id"]),
        tenant_fk("jobs", "job_id"), Index(None, "tenant_id", "job_id", "status"),
        CheckConstraint("status IN ('queued','running','waiting_for_approval','waiting_for_dependency',"
                        "'waiting_for_verification','partially_completed','completed','resolved','unresolved',"
                        "'blocked','failed','cancelled','expired')", name="status"),
    )
    plan_id: Mapped[UUID]
    version_id: Mapped[UUID]
    job_id: Mapped[UUID]
    requested_by: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(100))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cycle: Mapped[int]
    followup: Mapped[dict] = mapped_column(JSONB)


class RecoveryActionRun(TenantRecord, Base):
    __tablename__ = "recovery_action_runs"
    __table_args__ = (
        tenant_key(), tenant_fk("recovery_executions", "execution_id"),
        UniqueConstraint("tenant_id", "execution_id", "action_id"),
        UniqueConstraint("tenant_id", "id", "execution_id"),
        ForeignKeyConstraint(["tenant_id", "version_id", "action_id", "payload_hash"],
                             ["recovery_actions.tenant_id", "recovery_actions.version_id", "recovery_actions.id",
                              "recovery_actions.payload_hash"]),
        CheckConstraint("status IN ('queued','awaiting_approval','waiting_for_dependency','preflight_running',"
                        "'executing','succeeded','retry_scheduled','blocked','failed','cancelled','skipped',"
                        "'outcome_unknown')", name="status"),
    )
    execution_id: Mapped[UUID]
    version_id: Mapped[UUID]
    action_id: Mapped[UUID]
    payload_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    intent: Mapped[dict] = mapped_column(JSONB)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict] = mapped_column(JSONB)
    attempts: Mapped[int]


class ApprovalConsumption(TenantRecord, Base):
    __tablename__ = "approval_consumptions"
    __table_args__ = (tenant_fk("recovery_approvals", "approval_id"), tenant_fk("recovery_action_runs", "action_run_id"),
                      UniqueConstraint("tenant_id", "approval_id"), UniqueConstraint("tenant_id", "action_run_id"))
    approval_id: Mapped[UUID]
    action_run_id: Mapped[UUID]
    binding: Mapped[dict] = mapped_column(JSONB)


class ScheduledWork(TenantRecord, Base):
    __tablename__ = "scheduled_work"
    __table_args__ = (
        tenant_fk("recovery_executions", "execution_id"),
        ForeignKeyConstraint(["tenant_id", "action_run_id", "execution_id"],
                             ["recovery_action_runs.tenant_id", "recovery_action_runs.id",
                              "recovery_action_runs.execution_id"]),
        UniqueConstraint("tenant_id", "deduplication_key"),
        Index(None, "status", "due_at"), Index(None, "status", "lease_until"),
        CheckConstraint("status IN ('pending','published','running','done')", name="status"),
        CheckConstraint("kind IN ('action','verify','followup','monitor','investigate')", name="kind"),
    )
    execution_id: Mapped[UUID | None]
    action_run_id: Mapped[UUID | None]
    kind: Mapped[str] = mapped_column(String(24))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None]
    status: Mapped[str] = mapped_column(String(16))
    dispatch_count: Mapped[int]
    deduplication_key: Mapped[str] = mapped_column(String(160))
    data: Mapped[dict] = mapped_column(JSONB)


class ExecutionEvent(TenantRecord, Base):
    __tablename__ = "execution_events"
    __table_args__ = (tenant_fk("recovery_executions", "execution_id"),
                      Index(None, "tenant_id", "execution_id", "created_at"))
    execution_id: Mapped[UUID]
    event: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict] = mapped_column(JSONB)


class VerificationRun(TenantRecord, Base):
    __tablename__ = "verification_runs"
    __table_args__ = (tenant_fk("recovery_executions", "execution_id"),
                      UniqueConstraint("tenant_id", "execution_id", "finding_id", "attempt"))
    execution_id: Mapped[UUID]
    finding_id: Mapped[UUID]
    attempt: Mapped[int]
    outcome: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[list] = mapped_column(JSONB)


class SyntheticDelivery(TenantRecord, Base):
    __tablename__ = "synthetic_deliveries"
    __table_args__ = (tenant_fk("recovery_executions", "execution_id"),
                      tenant_fk("recovery_action_runs", "action_run_id"),
                      UniqueConstraint("tenant_id", "action_run_id"), UniqueConstraint("tenant_id", "deduplication_key"))
    execution_id: Mapped[UUID]
    action_run_id: Mapped[UUID]
    payload_hash: Mapped[str] = mapped_column(String(64))
    deduplication_key: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSONB)


class SyntheticObservation(TenantRecord, Base):
    __tablename__ = "synthetic_observations"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "execution_id", "job_id"],
                             ["recovery_executions.tenant_id", "recovery_executions.id", "recovery_executions.job_id"]),
        Index(None, "tenant_id", "execution_id", "finding_id"),
    )
    execution_id: Mapped[UUID]
    job_id: Mapped[UUID]
    finding_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(40))
    body: Mapped[str] = mapped_column(Text)
