from datetime import UTC
from typing import Literal
from uuid import UUID

from mcp.server.fastmcp import Context
from pydantic import AwareDatetime

from backend.app.mcp_servers.runtime import build_app, missing, principal_from, read, server, write
from backend.app.models.entities import Activity, AgencyUser, Application, Candidate, Job, StageHistory, Task
from backend.app.schemas.evidence import Body, Key, Limit, Offset, Title, ToolResult
from backend.app.services.evidence import page, single
from backend.app.services.recruitment import job, jobs

mcp = server("recruitment")
ACTIVITY_FIELDS = ("job_id", "actor", "kind", "body")
TASK_FIELDS = ("job_id", "assignee_id", "title", "status", "due_at")


@mcp.tool()
async def list_jobs(
    ctx: Context, status: Literal["open", "paused", "closed"] | None = None,
    limit: Limit = 20, offset: Offset = 0,
) -> ToolResult:
    """List authenticated-tenant jobs, optionally filtered by status. The evidence timestamp is the last job update."""
    return await read(ctx, lambda repo: jobs(repo, status, limit, offset))


@mcp.tool()
async def get_job(job_id: UUID, ctx: Context) -> ToolResult:
    """Look up a visible job by UUID, including its brief, client UUID and owning recruiter UUID."""
    return await read(ctx, lambda repo: job(repo, job_id))


@mcp.tool()
async def get_pipeline(
    job_id: UUID, ctx: Context, view: Literal["applications", "history"] = "applications",
    limit: Limit = 20, offset: Offset = 0,
) -> ToolResult:
    """Page through a job's current application stages or historical stage changes using the specified view."""
    def lookup(repo):
        if repo.get(Job, job_id) is None:
            return missing()
        if view == "history":
            application_ids = repo.select_ids(Application, Application.job_id == job_id)
            rows = repo.page(StageHistory, StageHistory.application_id.in_(application_ids),
                             limit=limit, offset=offset, order=(StageHistory.created_at,))
            return page("recruitment", rows, ("application_id", "stage"))
        rows = repo.page(Application, Application.job_id == job_id, limit=limit, offset=offset)
        return page("recruitment", rows, ("job_id", "candidate_id", "stage"), "stage_entered_at")

    return await read(ctx, lookup)


@mcp.tool()
async def get_candidate(candidate_id: UUID, ctx: Context) -> ToolResult:
    """Retrieve a synthetic candidate's name, contact address and staffing focus for pipeline follow-up."""
    return await read(ctx, lambda repo: single(
        "recruitment", repo.get(Candidate, candidate_id), ("name", "email", "focus")
    ))


@mcp.tool()
async def get_activities(
    job_id: UUID, ctx: Context, limit: Limit = 20, offset: Offset = 0, sandbox_execution_id: UUID | None = None,
) -> ToolResult:
    """Page through notes and other activities for a visible job, newest first."""
    def lookup(repo):
        if repo.get(Job, job_id) is None:
            return missing()
        if sandbox_execution_id is not None:
            from backend.app.models.entities import RecoveryExecution, SyntheticObservation

            execution = repo.get(RecoveryExecution, sandbox_execution_id)
            if execution is None or execution.job_id != job_id:
                return missing()
            rows = repo.page(SyntheticObservation, SyntheticObservation.execution_id == sandbox_execution_id,
                             limit=limit, offset=offset, order=(SyntheticObservation.created_at,))
            return page("recruitment", rows, ("job_id", "execution_id", "finding_id", "kind", "body"))
        rows = repo.page(Activity, Activity.job_id == job_id, limit=limit, offset=offset,
                         order=(Activity.created_at.desc(),))
        return page("recruitment", rows, ACTIVITY_FIELDS)
    return await read(ctx, lookup)


@mcp.tool()
async def get_tasks(job_id: UUID, ctx: Context, limit: Limit = 20, offset: Offset = 0) -> ToolResult:
    """Page through a visible job's tasks ordered by due time, including their assignees and status."""
    def lookup(repo):
        if repo.get(Job, job_id) is None:
            return missing()
        rows = repo.page(Task, Task.job_id == job_id, limit=limit, offset=offset, order=(Task.due_at,))
        return page("recruitment", rows, TASK_FIELDS)
    return await read(ctx, lookup)


@mcp.tool()
async def create_note(job_id: UUID, body: Body, idempotency_key: Key, ctx: Context) -> ToolResult:
    """Append a local note to a visible job. Requires write scope and a caller-supplied idempotency key."""
    payload = {"job_id": job_id, "body": body}
    actor = principal_from(ctx).name

    def create(repo):
        if repo.get(Job, job_id) is None:
            return missing()
        note = repo.add(Activity, **payload, actor=actor, kind="note")
        return single("recruitment", note, ACTIVITY_FIELDS)
    return await write(ctx, "create_note", idempotency_key, payload, create)


@mcp.tool()
async def create_task(
    job_id: UUID, assignee_id: UUID, title: Title, due_at: AwareDatetime,
    idempotency_key: Key, ctx: Context,
) -> ToolResult:
    """Create an open local follow-up task for a visible job and agency user. Requires write scope and an idempotency key."""
    payload = {"job_id": job_id, "assignee_id": assignee_id, "title": title, "due_at": due_at.astimezone(UTC)}

    def create(repo):
        if repo.get(Job, job_id) is None or repo.get(AgencyUser, assignee_id) is None:
            return missing()
        return single("recruitment", repo.add(Task, **payload, status="open"), TASK_FIELDS)
    return await write(ctx, "create_task", idempotency_key, payload, create)


app = build_app(mcp)
