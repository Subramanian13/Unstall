from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select

from backend.app.api.auth import Authenticated, require_scope, tenant_for_path
from backend.app.api.console import router as console_router
from backend.app.api.chat import router as chat_router
from backend.app.api.workspace import router as workspace_router
from backend.app.api.demo import router as demo_router
from backend.app.api.dashboard import router as dashboard_router
from backend.app.api.investigations import router
from backend.app.api.executions import router as executions_router
from backend.app.api.recovery import router as recovery_router
from backend.app.core.identity import credentials
from backend.app.db.session import database_ready, session
from backend.app.models.entities import Agency
from backend.app.repositories.tenant import TenantRepository
from backend.app.schemas.evidence import ToolResult
from backend.app.services.recruitment import job, jobs


@asynccontextmanager
async def lifespan(_app):
    credentials()
    yield


app = FastAPI(
    title="Unstall synthetic sandbox", version="0.6.1",
    description="Tenant-scoped investigation, recovery planning, approvals, execution and verification.",
    lifespan=lifespan,
)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    if database_ready():
        return {"status": "ready"}
    return JSONResponse({"status": "unavailable"}, status_code=503)


@app.get("/sandbox/agencies")
def agencies(principal: Authenticated):
    require_scope(principal, "catalog")
    with session() as db:
        rows = db.scalars(select(Agency).order_by(Agency.slug).limit(50))
        return [{"id": row.id, "slug": row.slug, "name": row.name, "specialty": row.specialty} for row in rows]


@app.get("/agencies/{agency_slug}/jobs")
def list_jobs(
    agency_slug: str, principal: Authenticated, status: Literal["open", "paused", "closed"] | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20, offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> ToolResult:
    tenant_for_path(agency_slug, principal)
    with session() as db:
        return jobs(TenantRepository(db, principal.tenant_id), status, limit, offset)


@app.get("/agencies/{agency_slug}/jobs/{job_id}")
def job_details(agency_slug: str, job_id: UUID, principal: Authenticated) -> ToolResult:
    tenant_for_path(agency_slug, principal)
    with session() as db:
        result = job(TenantRepository(db, principal.tenant_id), job_id)
    if result.status == "not_found":
        raise HTTPException(404, result.detail)
    return result


app.include_router(router)
app.include_router(recovery_router)
app.include_router(executions_router)
app.include_router(dashboard_router)
app.include_router(console_router)
app.include_router(demo_router)

app.include_router(workspace_router)
app.include_router(chat_router)
