from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from backend.app.api.auth import Authenticated, require_scope, tenant_for_path
from backend.app.api.recovery import Limit, Offset, storage_call
from backend.app.db.session import session
from backend.app.execution import monitor, store
from backend.app.models.entities import (
    ExecutionEvent, RecoveryActionRun, RecoveryExecution, RecoveryPlanVersion, ScheduledWork, VerificationRun,
)
from backend.app.recovery.registry import RegistryError, get
from backend.app.schemas.console import ActionRun, ExecutionEventView, ExecutionSummary, ScanView, VerificationView

router = APIRouter(prefix="/agencies/{agency_slug}")


class ExecutionRequest(BaseModel):
    expected_version: int = Field(ge=1)


def read_execution(principal, execution_id=None, resource=None, limit=20, offset=0):
    require_scope(principal, "read")
    with session() as db:
        repo = store.scoped(db, principal.tenant_id)
        if execution_id is None:
            rows = db.execute(select(RecoveryExecution, RecoveryPlanVersion.number).join(
                RecoveryPlanVersion, (RecoveryPlanVersion.id == RecoveryExecution.version_id)
                & (RecoveryPlanVersion.tenant_id == RecoveryExecution.tenant_id),
            ).where(RecoveryExecution.tenant_id == repo.tenant_id)
              .order_by(RecoveryExecution.created_at.desc(), RecoveryExecution.id).limit(limit).offset(offset)).all()
            ids = [execution.id for execution, _ in rows]
            counts = {identity: (total, succeeded) for identity, total, succeeded in db.execute(select(
                RecoveryActionRun.execution_id, func.count(),
                func.count().filter(RecoveryActionRun.status == "succeeded"),
            ).where(RecoveryActionRun.tenant_id == repo.tenant_id, RecoveryActionRun.execution_id.in_(ids))
              .group_by(RecoveryActionRun.execution_id))}
            checks = dict(db.execute(select(VerificationRun.execution_id, func.count()).where(
                VerificationRun.tenant_id == repo.tenant_id, VerificationRun.execution_id.in_(ids),
            ).group_by(VerificationRun.execution_id)).all())
            return [{**store.describe(row), "plan_version": version,
                     "action_count": counts.get(row.id, (0, 0))[0],
                     "succeeded_actions": counts.get(row.id, (0, 0))[1],
                     "verification_checks": checks.get(row.id, 0)} for row, version in rows]
        execution = get(repo, RecoveryExecution, execution_id)
        if resource == "actions":
            return [{"id": run.id, "action_id": run.action_id, "status": run.status, "reason": run.reason,
                     "attempts": run.attempts, "result": run.result, "updated_at": run.updated_at,
                     "dispatched_at": run.dispatched_at, "completed_at": run.completed_at}
                    for run in store.run_rows(repo, execution)]
        if resource in {"trace", "verifications"}:
            model = ExecutionEvent if resource == "trace" else VerificationRun
            rows = db.scalars(select(model).where(model.tenant_id == repo.tenant_id,
                                                  model.execution_id == execution.id)
                              .order_by(model.created_at, model.id).limit(limit).offset(offset))
            fields = ("event", "details") if resource == "trace" else ("finding_id", "attempt", "outcome", "evidence")
            return [{"id": row.id, "created_at": row.created_at, **{key: getattr(row, key) for key in fields}}
                    for row in rows]
        return {**store.describe(execution), "plan_version": get(repo, RecoveryPlanVersion, execution.version_id).number}


@router.post("/recovery-plans/{plan_id}/execute", status_code=202, response_model=ExecutionSummary)
def start(agency_slug: str, plan_id: UUID, request: ExecutionRequest, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(store.begin, principal, plan_id, request.expected_version)


@router.get("/executions", response_model=list[ExecutionSummary])
def listing(agency_slug: str, principal: Authenticated, limit: Limit = 20, offset: Offset = 0):
    tenant_for_path(agency_slug, principal)
    return storage_call(read_execution, principal, None, None, limit, offset)


@router.get("/executions/{execution_id}", response_model=ExecutionSummary)
def details(agency_slug: str, execution_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(read_execution, principal, execution_id)


@router.get("/executions/{execution_id}/actions", response_model=list[ActionRun])
def actions(agency_slug: str, execution_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(read_execution, principal, execution_id, "actions")


@router.get("/executions/{execution_id}/trace", response_model=list[ExecutionEventView])
def trace(agency_slug: str, execution_id: UUID, principal: Authenticated, limit: Limit = 20, offset: Offset = 0):
    tenant_for_path(agency_slug, principal)
    return storage_call(read_execution, principal, execution_id, "trace", limit, offset)


@router.get("/executions/{execution_id}/verifications", response_model=list[VerificationView])
def verifications(agency_slug: str, execution_id: UUID, principal: Authenticated, limit: Limit = 20, offset: Offset = 0):
    tenant_for_path(agency_slug, principal)
    return storage_call(read_execution, principal, execution_id, "verifications", limit, offset)


@router.post("/executions/{execution_id}/cancel")
def cancel(agency_slug: str, execution_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(store.cancel, principal, execution_id)


@router.post("/executions/{execution_id}/retry", status_code=202)
def retry(agency_slug: str, execution_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(store.retry, principal, execution_id)


@router.post("/monitoring/scan", status_code=202, response_model=ScanView, response_model_exclude_none=True)
def scan(agency_slug: str, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(monitor.schedule_scan, principal)


def scan_result(principal, scan_id):
    require_scope(principal, "read")
    with session() as db:
        row = get(store.scoped(db, principal.tenant_id), ScheduledWork, scan_id)
        if row.kind != "monitor":
            raise RegistryError(404, "not_found")
        status = "failed" if row.status == "done" and row.data.get("error") else row.status
        return {"scan_id": row.id, "status": status, "result": row.data}


@router.get("/monitoring/scans/{scan_id}", response_model=ScanView)
def monitoring_result(agency_slug: str, scan_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(scan_result, principal, scan_id)
