from uuid import UUID

from backend.app.models.entities import AgencyUser, Job
from backend.app.repositories.tenant import TenantRepository
from backend.app.services.evidence import page, single

JOB_FIELDS = ("title", "status", "requirements", "company_id", "recruiter_id", "created_at")


def jobs(repo: TenantRepository, status: str | None, limit: int, offset: int):
    filters = (Job.status == status,) if status else ()
    return page("recruitment", repo.page(Job, *filters, limit=limit, offset=offset), JOB_FIELDS, "updated_at")


def job(repo: TenantRepository, job_id: UUID):
    return single("recruitment", repo.get(Job, job_id), JOB_FIELDS, "updated_at")


def agency_sender(repo: TenantRepository, job_id: UUID) -> str | None:
    job_record = repo.get(Job, job_id)
    if job_record is None:
        return None
    user = repo.get(AgencyUser, job_record.recruiter_id)
    return user.email if user else None
