from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from psycopg import Error as PostgresError
from sqlalchemy.exc import SQLAlchemyError

from backend.app.agent.config import evaluation_clock, settings_from_environment
from backend.app.api.auth import Authenticated, require_scope, tenant_for_path
from backend.app.schemas.console import InvestigationListItem, InvestigationTrace, Page
from backend.app.schemas.investigation import EvidenceSnapshot, InvestigationCreate, InvestigationResult
from backend.app.services.investigations import (
    InvestigationError, InvestigationService, get_investigation, list_investigations,
)

router = APIRouter(prefix="/agencies/{agency_slug}/investigations")
Limit = Annotated[int, Query(ge=1, le=50)]
Offset = Annotated[int, Query(ge=0, le=10_000)]


def service() -> InvestigationService:
    return InvestigationService()


Service = Annotated[InvestigationService, Depends(service)]


def error_response(error):
    if isinstance(error, InvestigationError):
        return HTTPException(error.status, error.reason)
    return HTTPException(503, "investigation_storage_unavailable")


def completed_response(result, status_code):
    if result.status == "recoverable_failure" or (
        result.status == "failed" and result.termination_reason.startswith(("model_", "connection_", "timeout"))
    ):
        return JSONResponse(result.model_dump(mode="json"), status_code=503)
    return JSONResponse(result.model_dump(mode="json"), status_code=status_code)


@router.post("", response_model=InvestigationResult, status_code=201)
async def start(agency_slug: str, request: InvestigationCreate, principal: Authenticated, backend: Service):
    tenant_for_path(agency_slug, principal)
    if request.reference_time is not None:
        require_scope(principal, "catalog")
    try:
        result = await backend.start(principal, request.job_id, request.reference_time)
        return completed_response(result, 201)
    except (InvestigationError, SQLAlchemyError, PostgresError, OSError) as error:
        raise error_response(error) from None


@router.get("", response_model=Page[InvestigationListItem])
def listing(agency_slug: str, principal: Authenticated, limit: Limit = 20, offset: Offset = 0):
    tenant_for_path(agency_slug, principal)
    try:
        return list_investigations(principal.tenant_id, limit, offset)
    except SQLAlchemyError as error:
        raise error_response(error) from None


def row_for(agency_slug, investigation_id, principal):
    tenant_for_path(agency_slug, principal)
    try:
        return get_investigation(principal.tenant_id, investigation_id)
    except (InvestigationError, SQLAlchemyError) as error:
        raise error_response(error) from None


@router.get("/configuration")
def configuration(agency_slug: str, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    settings = settings_from_environment()
    return {"reference_time": evaluation_clock().now(), "model": settings.model,
            "max_cost_usd": settings.max_cost_usd}


@router.get("/{investigation_id}", response_model=InvestigationResult)
def details(agency_slug: str, investigation_id: UUID, principal: Authenticated):
    return row_for(agency_slug, investigation_id, principal).result


def page(records, limit, offset):
    end = offset + limit
    return {"records": records[offset:end], "next_offset": end if end < len(records) and end <= 10_000 else None}


@router.get("/{investigation_id}/evidence", response_model=Page[EvidenceSnapshot])
def evidence(agency_slug: str, investigation_id: UUID, principal: Authenticated,
             limit: Limit = 20, offset: Offset = 0):
    return page(row_for(agency_slug, investigation_id, principal).evidence, limit, offset)


@router.get("/{investigation_id}/trace", response_model=InvestigationTrace)
def trace(agency_slug: str, investigation_id: UUID, principal: Authenticated,
          limit: Limit = 20, offset: Offset = 0):
    row = row_for(agency_slug, investigation_id, principal)
    return {
        **page(row.trace, limit, offset), "model": "scripted-demo" if row.initial_state.get("demo_scripted") else row.settings["model"],
        **{key: row.initial_state[key] for key in (
            "prompt_version", "graph_version", "validator_version", "model_config_version",
        ) if key in row.initial_state}, "status": row.status,
        "metrics": row.result["metrics"], "termination_reason": row.result["termination_reason"],
    }


@router.post("/{investigation_id}/resume", response_model=InvestigationResult)
async def resume(agency_slug: str, investigation_id: UUID, principal: Authenticated, backend: Service):
    tenant_for_path(agency_slug, principal)
    try:
        return completed_response(await backend.resume(principal, investigation_id), 200)
    except (InvestigationError, SQLAlchemyError, PostgresError, OSError) as error:
        raise error_response(error) from None
