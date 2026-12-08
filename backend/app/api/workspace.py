"""Read-only job projections for the recruitment workspace."""
from datetime import datetime
from uuid import UUID, uuid5

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import and_, case, select

from backend.app.api.auth import Authenticated, tenant_for_path
from backend.app.api.console import DirectoryJob
from backend.app.api.recovery import Limit, Offset, storage_call
from backend.app.db.session import session
from backend.app.execution import store
from backend.app.models.entities import (
    AgencyUser, ClientCompany, Investigation, Job, RecoveryApproval, RecoveryExecution,
    RecoveryPlanRow, RecoveryPlanVersion, VerificationRun,
)
from backend.app.recovery.registry import RegistryError, public_approval
from backend.app.schemas.console import Page
from backend.app.schemas.recovery import ApprovalResult

router = APIRouter(prefix="/agencies/{agency_slug}", tags=["Recruitment workspace"])


class WorkspaceIssue(BaseModel):
    id: UUID
    category: str
    summary: str
    outcome: str | None
    checked_at: datetime | None


class WorkspaceJob(DirectoryJob):
    investigation_id: UUID | None
    review_status: str | None
    reviewed_at: datetime | None
    identified_at: datetime | None
    health: str | None
    issues: list[WorkspaceIssue]
    plan_id: UUID | None
    plan_status: str | None
    execution_id: UUID | None
    execution_status: str | None
    execution_reason: str | None
    pending_decisions: int
    last_activity: datetime


class WorkspaceJobDetail(BaseModel):
    job: WorkspaceJob
    approvals: list[ApprovalResult]


def project_jobs(db, tenant, directory):
    job_ids = [row.id for row, _, _ in directory]
    review_rows = db.scalars(select(Investigation).where(
        Investigation.tenant_id == tenant, Investigation.job_id.in_(job_ids)
    ).distinct(Investigation.job_id).order_by(
        Investigation.job_id, case((Investigation.status.in_(("completed", "partial")), 0), else_=1),
        Investigation.created_at.desc(), Investigation.id.desc(),
    ))
    reviews = {row.job_id: row for row in review_rows}
    plan_rows = db.execute(select(RecoveryPlanRow, RecoveryPlanVersion).join(
        RecoveryPlanVersion, and_(RecoveryPlanVersion.tenant_id == RecoveryPlanRow.tenant_id,
                                  RecoveryPlanVersion.plan_id == RecoveryPlanRow.id,
                                  RecoveryPlanVersion.number == RecoveryPlanRow.version)
    ).where(RecoveryPlanRow.tenant_id == tenant,
            RecoveryPlanRow.investigation_id.in_([row.id for row in reviews.values()]))
      .distinct(RecoveryPlanRow.job_id).order_by(RecoveryPlanRow.job_id, RecoveryPlanRow.created_at.desc(),
                                                RecoveryPlanRow.id.desc())).all()
    plans = {plan.job_id: (plan, version) for plan, version in plan_rows}
    versions = {version.id: version for _, version in plan_rows}
    executions = {row.job_id: row for row in db.scalars(select(RecoveryExecution).where(
        RecoveryExecution.tenant_id == tenant, RecoveryExecution.version_id.in_(versions)))}
    checks = {(row.execution_id, row.finding_id): row for row in db.scalars(select(VerificationRun).where(
        VerificationRun.tenant_id == tenant, VerificationRun.execution_id.in_([row.id for row in executions.values()])
    ).order_by(VerificationRun.attempt))}
    approvals = {version: [] for version in versions}
    for row in db.scalars(select(RecoveryApproval).where(
        RecoveryApproval.tenant_id == tenant, RecoveryApproval.version_id.in_(versions)
    ).order_by(RecoveryApproval.created_at.desc(), RecoveryApproval.id)):
        approvals[row.version_id].append(public_approval(row, versions[row.version_id]))
    timestamp = store.now()
    result = []
    for job, client, recruiter in directory:
        review = reviews.get(job.id)
        plan, version = plans.get(job.id, (None, None))
        execution = executions.get(job.id)
        decisions = approvals.get(version.id, []) if version else []
        issues = []
        if review and review.status in {"completed", "partial"}:
            for finding in review.result.get("findings", []):
                key = uuid5(review.id, f"{tenant}:{job.id}:{finding['category']}")
                check = checks.get((execution.id, key)) if execution else None
                issues.append(WorkspaceIssue(id=key, category=finding["category"], summary=finding["summary"],
                                             outcome=check.outcome if check else None,
                                             checked_at=check.created_at if check else None))
        result.append(WorkspaceJobDetail(job=WorkspaceJob(
            id=job.id, title=job.title, client=client, recruiter=recruiter, recruiter_id=job.recruiter_id,
            status=job.status, updated_at=job.updated_at, investigation_id=review.id if review else None,
            review_status=review.status if review else None, reviewed_at=review.updated_at if review else None,
            identified_at=review.created_at if review else None, health=review.result.get("health") if review else None,
            issues=issues, plan_id=plan.id if plan else None,
            plan_status=("expired" if version.expires_at <= timestamp and plan.status in
                         {"ready_for_execution", "awaiting_approval", "partially_approved"} else plan.status) if plan else None,
            execution_id=execution.id if execution else None, execution_status=execution.status if execution else None,
            execution_reason=execution.reason if execution else None,
            pending_decisions=sum(row.status == "pending" and row.expires_at > timestamp for row in decisions),
            last_activity=max([job.updated_at] + [value for value in (
                review.updated_at if review else None, version.created_at if version else None,
                execution.updated_at if execution else None, *(row.decided_at for row in decisions),
            ) if value is not None]),
        ), approvals=decisions))
    return result


def read_jobs(tenant, limit=20, offset=0, job_id=None):
    with session() as db:
        query = select(Job, ClientCompany.name, AgencyUser.name).join(
            ClientCompany, and_(ClientCompany.id == Job.company_id, ClientCompany.tenant_id == Job.tenant_id)
        ).join(AgencyUser, and_(AgencyUser.id == Job.recruiter_id, AgencyUser.tenant_id == Job.tenant_id)
        ).where(Job.tenant_id == tenant).order_by(Job.title, Job.id)
        if job_id is not None:
            rows = db.execute(query.where(Job.id == job_id)).all()
            if not rows:
                raise RegistryError(404, "job_not_found")
            return project_jobs(db, tenant, rows)[0]
        rows = db.execute(query.limit(limit + 1).offset(offset)).all()
        return Page[WorkspaceJob](records=[item.job for item in project_jobs(db, tenant, rows[:limit])],
                                  next_offset=offset + limit if len(rows) > limit and offset + limit <= 10_000 else None)


@router.get("/job-workspace", response_model=Page[WorkspaceJob])
def workspace_jobs(agency_slug: str, principal: Authenticated, limit: Limit = 20, offset: Offset = 0):
    tenant_for_path(agency_slug, principal)
    return storage_call(read_jobs, principal.tenant_id, limit, offset)


@router.get("/job-workspace/{job_id}", response_model=WorkspaceJobDetail)
def workspace_job(agency_slug: str, job_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(read_jobs, principal.tenant_id, 20, 0, job_id)
