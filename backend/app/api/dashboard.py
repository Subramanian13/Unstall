"""Small, tenant-scoped read projections for the operator console."""
from datetime import datetime
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from backend.app.api.auth import Authenticated, tenant_for_path
from backend.app.api.recovery import Limit, Offset, storage_call
from backend.app.db.session import session
from backend.app.execution import store
from backend.app.models.entities import Investigation, Job, RecoveryApproval, RecoveryExecution, RecoveryPlanRow, RecoveryPlanVersion, ScheduledWork
from backend.app.recovery.registry import get

EVALUATION_SUMMARY = Path(__file__).resolve().parents[3] / "data/evaluation_summary.json"

router = APIRouter(prefix="/agencies/{agency_slug}", tags=["Console reads"])


class RiskJob(BaseModel):
    job_id: UUID
    title: str
    investigation_id: UUID
    investigated_at: datetime


class CommandCentre(BaseModel):
    active_jobs: int
    active_recoveries: int
    at_risk_jobs: int
    active_investigations: int
    executions_by_status: dict[str, int]
    pending_approvals: int
    verified_resolutions: int
    at_risk: list[RiskJob]
    next_offset: int | None


class VerificationWork(BaseModel):
    id: UUID
    finding_id: UUID
    attempt: int
    due_at: datetime
    status: str



class BenchmarkRun(BaseModel):
    label: str
    artifact: str
    jobs: int
    category: dict[str, float]
    evidence_supported: int
    evidence_predictions: int
    healthy_false_positives: dict[str, int]
    abstention: dict[str, int]
    additional_tool_calls: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    p50_ms: int
    p95_ms: int


class UsageSummary(BaseModel):
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float


class ValidationSummary(BaseModel):
    automated_tests_passed: int = 102
    scripted_scenarios: int
    scripted_verified_findings: int
    scripted_unresolved_executions: int
    scripted_blocked_executions: int
    worker_crash_recovered: bool
    broker_restart_recovered: bool
    live_reported_usage: UsageSummary
    live_usage_incomplete_attempts: int


class EvaluationSummary(BaseModel):
    dataset: str
    investigation_runs: list[BenchmarkRun]
    slice4_live_execution_usage: UsageSummary
    slice5_validation: ValidationSummary


def read_centre(tenant_id, limit, offset):
    with session() as db:
        repo = store.scoped(db, tenant_id)
        latest = select(Investigation.job_id, Investigation.id, Investigation.updated_at,
                        Investigation.result["health"].as_string().label("health"),
                        func.row_number().over(partition_by=Investigation.job_id, order_by=(
                            Investigation.created_at.desc(), Investigation.id.desc())).label("position")
                        ).where(Investigation.tenant_id == tenant_id,
                                Investigation.status.in_(("completed", "partial"))).subquery()
        risk = select(Job.id, Job.title, latest.c.id, latest.c.updated_at).join(
            latest, latest.c.job_id == Job.id).where(Job.tenant_id == tenant_id, Job.status == "open",
                                                    latest.c.position == 1, latest.c.health == "blocked")
        rows = db.execute(risk.order_by(latest.c.updated_at.desc(), Job.id).offset(offset).limit(limit + 1)).all()
        statuses = dict(db.execute(select(RecoveryExecution.status, func.count()).where(
            RecoveryExecution.tenant_id == tenant_id).group_by(RecoveryExecution.status)).all())
        pending = db.scalar(select(func.count()).select_from(RecoveryApproval).join(
            RecoveryPlanVersion, (RecoveryPlanVersion.id == RecoveryApproval.version_id)
            & (RecoveryPlanVersion.tenant_id == RecoveryApproval.tenant_id),
        ).join(
            RecoveryPlanRow, (RecoveryPlanRow.id == RecoveryApproval.plan_id)
            & (RecoveryPlanRow.tenant_id == RecoveryApproval.tenant_id)
            & (RecoveryPlanRow.version == RecoveryPlanVersion.number),
        ).where(RecoveryApproval.tenant_id == tenant_id, RecoveryApproval.status == "pending",
                RecoveryApproval.expires_at > store.now(),
                RecoveryPlanRow.status.in_(("awaiting_approval", "partially_approved"))))
        def count(model, *filters):
            return db.scalar(select(func.count()).select_from(model).where(model.tenant_id == repo.tenant_id, *filters))

        return CommandCentre(
            active_jobs=count(Job, Job.status == "open"),
            active_recoveries=count(RecoveryExecution, (RecoveryExecution.status.in_(
                ("queued", "running", "waiting_for_approval", "waiting_for_dependency", "waiting_for_verification")))
                | ((RecoveryExecution.status == "partially_completed")
                   & (RecoveryExecution.reason != "some_actions_could_not_finish"))),
            at_risk_jobs=db.scalar(select(func.count()).select_from(risk.subquery())),
            active_investigations=count(Investigation, Investigation.status == "running"),
            executions_by_status=statuses, pending_approvals=pending, verified_resolutions=statuses.get("resolved", 0),
            at_risk=[RiskJob(job_id=job, title=title, investigation_id=inv, investigated_at=updated)
                     for job, title, inv, updated in rows[:limit]],
            next_offset=offset + limit if len(rows) > limit and offset + limit <= 10_000 else None,
        )


@router.get("/command-centre", response_model=CommandCentre)
def command_centre(agency_slug: str, principal: Authenticated, limit: Limit = 20, offset: Offset = 0):
    """Project counts and at-risk jobs from persisted workflow state."""
    tenant_for_path(agency_slug, principal)
    return storage_call(read_centre, principal.tenant_id, limit, offset)


def scheduled(tenant_id, execution_id):
    with session() as db:
        repo = store.scoped(db, tenant_id)
        get(repo, RecoveryExecution, execution_id)
        rows = db.scalars(select(ScheduledWork).where(
            ScheduledWork.tenant_id == tenant_id, ScheduledWork.execution_id == execution_id,
            ScheduledWork.kind == "verify", ScheduledWork.status.in_(("pending", "published", "running")),
        ).order_by(ScheduledWork.due_at, ScheduledWork.id))
        return [VerificationWork(id=row.id, due_at=row.due_at, status=row.status,
                                 finding_id=row.data["finding_id"], attempt=row.data["attempt"]) for row in rows]


@router.get("/executions/{execution_id}/verification-schedule", response_model=list[VerificationWork])
def verification_schedule(agency_slug: str, execution_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(scheduled, principal.tenant_id, execution_id)


@router.get("/evaluation-summary", response_model=EvaluationSummary)
def evaluation_summary(agency_slug: str, principal: Authenticated):
    """Serve released aggregate metrics for fictional benchmark fixtures."""
    tenant_for_path(agency_slug, principal)
    return EvaluationSummary.model_validate_json(EVALUATION_SUMMARY.read_text())
