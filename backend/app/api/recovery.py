from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from backend.app.api.auth import Authenticated, require_scope, tenant_for_path
from backend.app.recovery import registry
from backend.app.recovery.workflow import PlanningWorkflow
from backend.app.schemas.console import Page, PlanListItem
from backend.app.schemas.recovery import (
    ApprovalCommand, ApprovalResult, PlanRequest, PlanRevision, RecoveryAction, RecoveryPlan,
)

router = APIRouter(prefix="/agencies/{agency_slug}")
Limit = Annotated[int, Query(ge=1, le=50)]
Offset = Annotated[int, Query(ge=0, le=10_000)]


def workflow_factory():
    return PlanningWorkflow


Workflow = Annotated[type[PlanningWorkflow], Depends(workflow_factory)]


def storage_call(call, *args):
    try:
        return call(*args)
    except registry.RegistryError as error:
        raise HTTPException(error.code, error.detail) from None
    except SQLAlchemyError:
        raise HTTPException(503, "recovery_storage_unavailable") from None


async def create(principal, investigation, plan_id, version, revision, factory):
    fingerprints = await run_in_threadpool(
        storage_call, registry.active_fingerprints, principal, investigation.job_id, plan_id,
    )
    try:
        workflow = factory(principal, plan_id, version, investigation.job_id, fingerprints, revision=revision)
        plan = await workflow.run(investigation)
    except LookupError:
        raise HTTPException(503, "reader_credential_unavailable") from None
    except SQLAlchemyError:
        raise HTTPException(503, "recovery_storage_unavailable") from None
    result = await run_in_threadpool(storage_call, registry.create_version, principal, plan, version - 1 or None)
    return result


@router.post("/recovery-plans", response_model=RecoveryPlan, status_code=201)
async def start(agency_slug: str, request: PlanRequest, principal: Authenticated, factory: Workflow):
    tenant_for_path(agency_slug, principal)
    require_scope(principal, "write")
    investigation = await run_in_threadpool(storage_call, registry.fetch_investigation, principal, request.investigation_id)
    plan_id = registry.plan_id_for(investigation.id)
    existing = await run_in_threadpool(storage_call, registry.existing_plan, principal, plan_id)
    if existing:
        raise HTTPException(409, "recovery_plan_already_exists")
    return await create(principal, investigation, plan_id, 1, None, factory)


@router.get("/recovery-plans", response_model=Page[PlanListItem])
def listing(agency_slug: str, principal: Authenticated, limit: Limit = 20, offset: Offset = 0):
    tenant_for_path(agency_slug, principal)
    return storage_call(registry.list_plans, principal, limit, offset)


@router.get("/recovery-plans/{plan_id}", response_model=RecoveryPlan)
def details(agency_slug: str, plan_id: UUID, principal: Authenticated, version: Annotated[int | None, Query(ge=1)] = None):
    tenant_for_path(agency_slug, principal)
    return storage_call(registry.fetch_plan, principal, plan_id, version)


@router.get("/recovery-plans/{plan_id}/actions", response_model=list[RecoveryAction])
def actions(agency_slug: str, plan_id: UUID, principal: Authenticated, version: Annotated[int | None, Query(ge=1)] = None):
    return details(agency_slug, plan_id, principal, version).actions


@router.get("/recovery-plans/{plan_id}/trace")
def trace(agency_slug: str, plan_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(registry.trace, principal, plan_id)


@router.post("/recovery-plans/{plan_id}/revise", response_model=RecoveryPlan, status_code=201)
async def revise(agency_slug: str, plan_id: UUID, request: PlanRevision, principal: Authenticated, factory: Workflow):
    tenant_for_path(agency_slug, principal)
    require_scope(principal, "write")
    plan = await run_in_threadpool(storage_call, registry.fetch_plan, principal, plan_id)
    if plan.version != request.expected_version or plan.status not in registry.REVISABLE:
        raise HTTPException(409, "plan_version_or_state_conflict")
    source = await run_in_threadpool(storage_call, registry.fetch_investigation, principal, plan.investigation_id)
    return await create(principal, source, plan_id, plan.version + 1, request.proposal, factory)


@router.post("/recovery-plans/{plan_id}/cancel")
def cancel(agency_slug: str, plan_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    require_scope(principal, "write")
    return storage_call(registry.cancel, principal, plan_id)


@router.get("/approvals", response_model=Page[ApprovalResult])
def approval_listing(agency_slug: str, principal: Authenticated, limit: Limit = 20, offset: Offset = 0):
    tenant_for_path(agency_slug, principal)
    return storage_call(registry.list_approvals, principal, limit, offset)


@router.post("/approvals/{approval_id}/{operation}", response_model=ApprovalResult)
def approve(agency_slug: str, approval_id: UUID, operation: Literal["approve", "reject", "revoke"],
            request: ApprovalCommand, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    require_scope(principal, "approve")
    return storage_call(registry.decide_approval, principal, approval_id, operation, request.expected_payload_hash)
