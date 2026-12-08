from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from mcp.server.fastmcp import Context
from pydantic import AwareDatetime

from backend.app.mcp_servers.runtime import build_app, missing, read, server
from backend.app.models.entities import AgencyUser, Application, Interview, Job
from backend.app.schemas.evidence import Evidence, Limit, Offset, ToolResult
from backend.app.services.evidence import page, single

mcp = server("calendar")
INTERVIEW_FIELDS = ("application_id", "recruiter_id", "title", "status", "starts_at", "ends_at")


@mcp.tool()
async def list_interviews(
    ctx: Context, job_id: UUID | None = None,
    status: Literal["pending", "scheduled", "completed", "cancelled"] | None = None,
    limit: Limit = 20, offset: Offset = 0,
) -> ToolResult:
    """Page through synthetic interviews, including unscheduled requests. Filter by visible job and interview status."""
    def lookup(repo):
        filters = []
        if job_id is not None:
            if repo.get(Job, job_id) is None:
                return missing()
            filters.append(Interview.application_id.in_(repo.select_ids(Application, Application.job_id == job_id)))
        if status is not None:
            filters.append(Interview.status == status)
        rows = repo.page(Interview, *filters, limit=limit, offset=offset, order=(Interview.starts_at.nulls_last(),))
        return page("calendar", rows, INTERVIEW_FIELDS)
    return await read(ctx, lookup)


@mcp.tool()
async def get_interview(interview_id: UUID, ctx: Context) -> ToolResult:
    """Retrieve an interview by UUID, including its booking status and any start and end timestamps."""
    return await read(ctx, lambda repo: single("calendar", repo.get(Interview, interview_id), INTERVIEW_FIELDS))


@mcp.tool()
async def get_availability(
    recruiter_id: UUID, starts_at: AwareDatetime, ends_at: AwareDatetime, ctx: Context,
) -> ToolResult:
    """Find gaps in a visible recruiter's synthetic interview calendar over a window of up to seven days."""
    def lookup(repo):
        if repo.get(AgencyUser, recruiter_id) is None:
            return missing()
        if not timedelta(0) < ends_at - starts_at <= timedelta(days=7):
            return ToolResult(status="invalid_input", detail="Availability requires a positive window of up to seven days")
        busy, next_offset = repo.page(
            Interview, Interview.recruiter_id == recruiter_id, Interview.status.in_(("scheduled", "completed")),
            Interview.starts_at < ends_at, Interview.ends_at > starts_at,
            limit=49, offset=0, order=(Interview.starts_at,),
        )
        if next_offset is not None:
            return ToolResult(status="invalid_input", detail="Too many interviews in this window. Use a shorter window.")
        gaps = []
        cursor = starts_at
        for interview in busy:
            if interview.starts_at > cursor:
                gaps.append((cursor, interview.starts_at))
            cursor = max(cursor, interview.ends_at)
        if cursor < ends_at:
            gaps.append((cursor, ends_at))
        observed_at = datetime.now(UTC)
        records = []
        for start, end in gaps:
            record_id = uuid5(NAMESPACE_URL, f"urn:unstall:calendar:{recruiter_id}:{start.timestamp()}:{end.timestamp()}")
            records.append(Evidence(
                evidence_id=f"calendar:availability:{record_id}", source_system="calendar", record_id=record_id,
                timestamp=observed_at,
                content={"recruiter_id": str(recruiter_id), "starts_at": start.isoformat(),
                         "ends_at": end.isoformat(), "status": "no_recorded_interview"},
            ))
        return ToolResult(records=records)
    return await read(ctx, lookup)


app = build_app(mcp)
