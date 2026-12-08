"""Authenticated identity and directory projections for the local console."""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import and_, select

from backend.app.api.auth import Authenticated, tenant_for_path
from backend.app.api.recovery import Limit, Offset, storage_call
from backend.app.db.session import session
from backend.app.models.entities import Agency, AgencyUser, ClientCompany, Job

router = APIRouter(tags=["Console"])


class ConsoleSession(BaseModel):
    agency_slug: str
    agency_name: str
    actor: str
    scopes: list[str]
    demo: bool


class DirectoryJob(BaseModel):
    id: UUID
    title: str
    client: str
    recruiter: str
    recruiter_id: UUID
    status: str
    updated_at: datetime


class DirectoryPage(BaseModel):
    records: list[DirectoryJob]
    next_offset: int | None


def agency(tenant):
    with session() as db:
        item = db.get(Agency, tenant)
        if item:
            return item.slug, item.name
    from backend.app.recovery.registry import RegistryError

    raise RegistryError(404, "agency_not_found")


@router.get("/session", response_model=ConsoleSession)
def current_session(principal: Authenticated):
    from backend.app.api.demo import enabled

    slug, name = storage_call(agency, principal.tenant_id)
    return ConsoleSession(agency_slug=slug, agency_name=name, actor=principal.name,
                          scopes=sorted(principal.scopes), demo=enabled())


def read_directory(tenant, limit, offset):
    with session() as db:
        rows = db.execute(select(Job, ClientCompany.name, AgencyUser.name).join(
            ClientCompany, and_(ClientCompany.id == Job.company_id, ClientCompany.tenant_id == Job.tenant_id)
        ).join(
            AgencyUser, and_(AgencyUser.id == Job.recruiter_id, AgencyUser.tenant_id == Job.tenant_id)
        ).where(Job.tenant_id == tenant).order_by(Job.title, Job.id).offset(offset).limit(limit + 1)).all()
        return DirectoryPage(records=[
            DirectoryJob(id=job.id, title=job.title, client=client, recruiter=recruiter,
                         recruiter_id=job.recruiter_id, status=job.status, updated_at=job.updated_at)
            for job, client, recruiter in rows[:limit]
        ], next_offset=offset + limit if len(rows) > limit and offset + limit <= 10_000 else None)


@router.get("/agencies/{agency_slug}/directory", response_model=DirectoryPage)
def directory(agency_slug: str, principal: Authenticated, limit: Limit = 20, offset: Offset = 0):
    tenant_for_path(agency_slug, principal)
    return storage_call(read_directory, principal.tenant_id, limit, offset)
