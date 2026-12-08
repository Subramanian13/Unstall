import asyncio
from collections import Counter
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from backend.app.core.identity import fixture_id
from backend.app.db.session import session
from backend.app.integrations.mcp_client import MCPClientError, SandboxMCPClient, server_urls
from backend.app.models.entities import AuditEvent
from backend.app.repositories.tenant import TenantRepository

pytestmark = pytest.mark.integration
SLUG = "meridian-search"
OTHER = "copperbyte-staffing"
JOB = str(fixture_id(f"{SLUG}/job/0"))
THREAD = str(fixture_id(f"{SLUG}/job/0/thread"))
RECRUITER = str(fixture_id(f"{SLUG}/user/0"))

TOOLS = {
    "recruitment": {"list_jobs", "get_job", "get_pipeline", "get_candidate", "get_activities", "get_tasks",
                    "create_note", "create_task"},
    "communication": {"search_emails", "get_email_thread", "create_draft", "send_approved_email"},
    "calendar": {"list_interviews", "get_interview", "get_availability"},
    "knowledge": {"get_agency_policy", "get_client_policy", "search_playbooks"},
}


@pytest.mark.parametrize("server", TOOLS)
async def test_discovers_tools_with_schemas(reader, server):
    tools = await reader.discover(server)
    assert {tool.name for tool in tools} == TOOLS[server]
    for tool in tools:
        assert tool.description
        assert tool.inputSchema["type"] == "object"
        assert "tenant_id" not in tool.inputSchema["properties"]
        assert tool.outputSchema["properties"]["records"]["maxItems"] == 50


@pytest.mark.parametrize(
    ("server", "tool", "args"),
    [
        ("recruitment", "list_jobs", {}),
        ("recruitment", "get_job", {"job_id": JOB}),
        ("recruitment", "get_pipeline", {"job_id": JOB}),
        ("recruitment", "get_pipeline", {"job_id": JOB, "view": "history"}),
        ("recruitment", "get_candidate", {"candidate_id": str(fixture_id(f"{SLUG}/candidate/0"))}),
        ("recruitment", "get_activities", {"job_id": JOB}),
        ("recruitment", "get_tasks", {"job_id": JOB}),
        ("communication", "search_emails", {"query": "scorecard", "job_id": JOB}),
        ("communication", "get_email_thread", {"thread_id": THREAD}),
        ("calendar", "list_interviews", {"job_id": JOB}),
        ("calendar", "get_interview", {"interview_id": str(fixture_id(f"{SLUG}/job/0/application/0/interview"))}),
        ("calendar", "get_availability", {"recruiter_id": RECRUITER}),
        ("knowledge", "get_agency_policy", {}),
        ("knowledge", "get_client_policy", {"company_id": str(fixture_id(f"{SLUG}/client/0"))}),
        ("knowledge", "search_playbooks", {"query": "feedback"}),
    ],
)
async def test_invokes_remote_read_tool(reader, server, tool, args):
    if tool == "get_availability":
        job = await reader.call("recruitment", "get_job", {"job_id": JOB})
        updated_at = job.records[0].timestamp
        args = {**args, "starts_at": (updated_at - timedelta(hours=3)).isoformat(),
                "ends_at": (updated_at - timedelta(hours=1)).isoformat()}
    result = await reader.call(server, tool, args)
    assert result.status == "ok" and result.records
    assert all(record.source_system == server and record.timestamp.tzinfo for record in result.records)
    assert all(record.evidence_id and record.content for record in result.records)
    if tool == "get_availability":
        assert [row.content["status"] for row in result.records] == ["no_recorded_interview"] * 2
        assert datetime.fromisoformat(result.records[0].content["ends_at"]) == updated_at - timedelta(hours=2)
        assert datetime.fromisoformat(result.records[1].content["starts_at"]) == updated_at - timedelta(minutes=75)


async def test_job_pagination(reader):
    offset = 0
    ids = []
    while offset is not None:
        result = await reader.call("recruitment", "list_jobs", {"limit": 3, "offset": offset})
        assert len(result.records) <= 3
        ids.extend(record.record_id for record in result.records)
        offset = result.next_offset
    assert len(ids) == len(set(ids)) == 8


async def test_thread_pagination(reader):
    first = await reader.call("communication", "get_email_thread", {"thread_id": THREAD, "limit": 3})
    second = await reader.call("communication", "get_email_thread", {
        "thread_id": THREAD, "limit": 3, "offset": first.next_offset,
    })
    assert first.records[0] == second.records[0]
    assert first.next_offset == 2 and second.next_offset == 4
    assert set(row.record_id for row in first.records[1:]).isdisjoint(row.record_id for row in second.records[1:])


@pytest.mark.parametrize("job_id", [str(uuid4()), str(fixture_id(f"{OTHER}/job/0"))])
async def test_missing_and_cross_tenant_records(reader, job_id):
    result = await reader.call("recruitment", "get_job", {"job_id": job_id})
    assert result.status == "not_found" and not result.records


async def test_tenant_context_cannot_be_overridden(reader, token):
    foreign = SandboxMCPClient(server_urls(), token(OTHER))
    local_result, foreign_result = await asyncio.gather(
        reader.call("recruitment", "list_jobs", {"tenant_id": str(fixture_id(OTHER))}),
        foreign.call("recruitment", "list_jobs", {}),
    )
    assert set(row.record_id for row in local_result.records).isdisjoint(
        row.record_id for row in foreign_result.records
    )
    response = await foreign.call("communication", "get_email_thread", {"thread_id": THREAD})
    assert response.status == "not_found"


@pytest.mark.parametrize(
    ("server", "tool", "args"),
    [
        ("recruitment", "list_jobs", {"limit": 51}),
        ("recruitment", "get_job", {"job_id": "invalid"}),
        ("recruitment", "create_note", {"job_id": JOB, "body": "A" * 4001, "idempotency_key": "test"}),
        ("communication", "create_draft", {
            "thread_id": THREAD, "recipient": "someone@example.com", "body": "test", "idempotency_key": "test",
        }),
    ],
)
async def test_invalid_mcp_input(operator, server, tool, args):
    with pytest.raises(MCPClientError, match="tool_error"):
        await operator.call(server, tool, args)


def audit_events(key):
    with session() as db:
        repo = TenantRepository(db, fixture_id(SLUG))
        return repo.page(AuditEvent, AuditEvent.idempotency_key == key, limit=50, offset=0)[0]


async def test_read_only_token_cannot_write(reader):
    key = uuid4().hex
    result = await reader.call("recruitment", "create_note", {
        "job_id": JOB, "body": "Read-only write test", "idempotency_key": key,
    })
    assert result.status == "forbidden"
    assert {event.outcome for event in audit_events(key)} == {"attempted", "denied"}


async def test_concurrent_write_idempotency_and_audit(operator):
    key = uuid4().hex
    args = {"job_id": JOB, "body": "Concurrent note test", "idempotency_key": key}
    first, second = await asyncio.gather(
        operator.call("recruitment", "create_note", args),
        operator.call("recruitment", "create_note", args),
    )
    assert first.records == second.records and first.records
    assert {first.replayed, second.replayed} == {True, False}
    conflict = await operator.call("recruitment", "create_note", {**args, "body": "Mismatched note"})
    assert conflict.status == "conflict"
    events = audit_events(key)
    assert Counter(event.outcome for event in events) == Counter(attempted=3, succeeded=1, replayed=1, denied=1)
    assert sorted(Counter(event.attempt_id for event in events).values()) == [2, 2, 2]
    activities = await operator.call("recruitment", "get_activities", {"job_id": JOB, "limit": 50})
    assert sum(record.record_id == first.records[0].record_id for record in activities.records) == 1


async def test_task_retry_and_cross_tenant_assignee(operator):
    args = {"job_id": JOB, "assignee_id": RECRUITER, "title": "Check handoff",
            "due_at": "2026-12-07T10:30:00Z", "idempotency_key": uuid4().hex}
    first = await operator.call("recruitment", "create_task", args)
    replay = await operator.call("recruitment", "create_task", args)
    assert first.status == "ok" and replay.replayed and first.records == replay.records
    result = await operator.call("recruitment", "create_task", {
        **args, "assignee_id": str(fixture_id(f"{OTHER}/user/0")), "idempotency_key": uuid4().hex,
    })
    assert result.status == "not_found"


async def test_draft_retry_and_unapproved_send(operator):
    args = {"thread_id": THREAD, "recipient": "panel@asterbreak.invalid", "body": "Local draft",
            "idempotency_key": uuid4().hex}
    draft = await operator.call("communication", "create_draft", args)
    replay = await operator.call("communication", "create_draft", args)
    assert draft.records == replay.records and replay.replayed and draft.records[0].content["state"] == "draft"
    key = uuid4().hex
    response = await operator.call("communication", "send_approved_email", {
        "draft_id": str(draft.records[0].record_id), "approval_id": str(uuid4()), "idempotency_key": key,
    })
    assert response.status == "approval_required"
    assert {event.outcome for event in audit_events(key)} == {"attempted", "denied"}
    messages = await operator.call("communication", "get_email_thread", {"thread_id": THREAD, "limit": 50})
    assert any(record == draft.records[0] for record in messages.records)


async def test_mcp_requires_authentication():
    async with httpx.AsyncClient(trust_env=False) as client:
        response = await client.post(server_urls()["recruitment"], json={
            "jsonrpc": "2.0", "method": "tools/list", "id": 1,
        })
    assert response.status_code == 401


async def test_connection_failure_and_timeout(token):
    async def hang(reader, writer):
        try:
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()

    service = await asyncio.start_server(hang, "127.0.0.1", 0)
    port = service.sockets[0].getsockname()[1]
    urls = {"calendar": f"http://127.0.0.1:{port}/mcp"}
    async with service:
        with pytest.raises(MCPClientError, match="timeout"):
            await SandboxMCPClient(urls, token(), timeout=0.3).discover("calendar")
    with pytest.raises(MCPClientError, match="connection_or_protocol_failure"):
        await SandboxMCPClient(urls, token()).discover("calendar")


async def test_recent_messages_require_and_stay_within_job_scope(reader):
    missing_scope = await reader.call("communication", "search_emails", {})
    assert missing_scope.status == "invalid_input"
    first = await reader.call("communication", "search_emails", {"job_id": JOB, "limit": 2})
    assert first.next_offset == 2
    assert all(row.content["thread_id"] == THREAD and row.content["state"] != "draft" for row in first.records)
    second = await reader.call("communication", "search_emails", {
        "job_id": JOB, "limit": 2, "offset": first.next_offset,
    })
    assert {row.record_id for row in first.records}.isdisjoint(row.record_id for row in second.records)
    foreign = await reader.call("communication", "search_emails", {"job_id": str(fixture_id(f"{OTHER}/job/0"))})
    assert foreign.status == "not_found"
