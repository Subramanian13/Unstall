from typing import Annotated
from uuid import UUID

from mcp.server.fastmcp import Context
from pydantic import Field
from sqlalchemy import or_

from backend.app.mcp_servers.runtime import build_app, missing, read, server, write
from backend.app.models.entities import Job, Message, Thread
from backend.app.schemas.evidence import Body, Key, Limit, Offset, Query, SandboxEmail, ToolResult
from backend.app.services.evidence import page, single
from backend.app.services.recruitment import agency_sender

mcp = server("communication")
MESSAGE_FIELDS = ("thread_id", "sender", "recipient", "state", "body")
ThreadLimit = Annotated[int, Field(ge=2, le=50)]


@mcp.tool()
async def search_emails(
    ctx: Context, query: Query | None = None, job_id: UUID | None = None, limit: Limit = 20, offset: Offset = 0,
) -> ToolResult:
    """Find historical messages by literal substring in subject or body. Omit query to list recent messages for a specific job."""
    def lookup(repo):
        if query is None and job_id is None:
            return ToolResult(status="invalid_input", detail="A job is required when listing recent messages")
        if job_id is not None and repo.get(Job, job_id) is None:
            return missing()
        job_filter = (Thread.job_id == job_id,) if job_id is not None else ()
        thread_ids = repo.select_ids(Thread, *job_filter)
        filters = [Message.thread_id.in_(thread_ids), Message.state != "draft"]
        if query is not None:
            subject_matches = repo.select_ids(Thread, *job_filter, Thread.subject.icontains(query, autoescape=True))
            filters.append(or_(Message.body.icontains(query, autoescape=True), Message.thread_id.in_(subject_matches)))
        rows = repo.page(
            Message, *filters,
            limit=limit, offset=offset, order=(Message.created_at.desc(),),
        )
        return page("communication", rows, MESSAGE_FIELDS)
    return await read(ctx, lookup)


@mcp.tool()
async def get_email_thread(thread_id: UUID, ctx: Context, limit: ThreadLimit = 20, offset: Offset = 0) -> ToolResult:
    """Get a visible thread and page through its messages including local drafts, oldest first. Limit counts all evidence records."""
    def lookup(repo):
        thread = repo.get(Thread, thread_id)
        if thread is None:
            return missing()
        result = single("communication", thread, ("job_id", "subject"))
        rows = repo.page(Message, Message.thread_id == thread_id,
                         limit=limit - 1, offset=offset, order=(Message.created_at,))
        messages = page("communication", rows, MESSAGE_FIELDS)
        return ToolResult(records=result.records + messages.records, next_offset=messages.next_offset)
    return await read(ctx, lookup)


@mcp.tool()
async def create_draft(
    thread_id: UUID, recipient: SandboxEmail, body: Body, idempotency_key: Key, ctx: Context,
) -> ToolResult:
    """Save a local draft reply on a visible thread for a synthetic .invalid recipient. Requires write scope and an idempotency key."""
    payload = {"thread_id": thread_id, "recipient": recipient, "body": body}

    def create(repo):
        thread = repo.get(Thread, thread_id)
        if thread is None:
            return missing()
        sender = agency_sender(repo, thread.job_id)
        if sender is None:
            return missing()
        return single("communication", repo.add(Message, **payload, sender=sender, state="draft"), MESSAGE_FIELDS)
    return await write(ctx, "create_draft", idempotency_key, payload, create)


@mcp.tool()
async def send_approved_email(
    draft_id: UUID, approval_id: UUID, idempotency_key: Key, ctx: Context,
) -> ToolResult:
    """Request simulated sending for a draft. Slice 1 has no approval store, so every send fails closed and is audited."""
    return await write(
        ctx, "send_approved_email", idempotency_key, {"draft_id": draft_id, "approval_id": approval_id},
        lambda _repo: ToolResult(status="approval_required", detail="Sending is disabled without a server-side approval"),
    )


app = build_app(mcp)
