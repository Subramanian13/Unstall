"""Run against an isolated Compose project with its actual worker, Beat, broker, and MCP servers."""
import asyncio
from datetime import timedelta
import os
from uuid import UUID

import pytest
from sqlalchemy import func, select

from backend.app.core.identity import fixture_id
from backend.app.db.session import session
from backend.app.execution import store
from backend.app.models.entities import ApprovalConsumption, AuditEvent, Job, ScheduledWork, SyntheticDelivery
from backend.tests.test_recovery_integration import AGENCY, JOB, OTHER, PREFIX, reviewed, sandbox_api
from scripts.execution_simulator import advance, record

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    os.getenv("UNSTALL_EXECUTION_E2E") != "1", reason="requires the isolated execution Compose project",
)]
TENANT = fixture_id(AGENCY)


async def poll(client, path, test, seconds=35):
    async with asyncio.timeout(seconds):
        while True:
            response = await client.get(path)
            assert response.status_code == 200, response.text
            value = response.json()
            if test(value):
                return value
            await asyncio.sleep(.25)


async def create(operator, investigation):
    response = await operator.post(f"{PREFIX}/recovery-plans", json={"investigation_id": str(investigation)})
    assert response.status_code == 201, response.text
    return response.json()


async def start(operator, plan):
    response = await operator.post(f"{PREFIX}/recovery-plans/{plan['id']}/execute",
                                   json={"expected_version": plan["version"]})
    assert response.status_code == 202, response.text
    return UUID(response.json()["id"])


async def approval_for(approver, plan):
    action = next(action for action in plan["actions"] if action["action_type"] == "SEND_CLIENT_EMAIL")
    page = (await approver.get(f"{PREFIX}/approvals", params={"limit": 50})).json()
    row = next(row for row in page["records"] if row["action_id"] == action["id"])
    return f"{PREFIX}/approvals/{row['id']}/approve", {"expected_payload_hash": action["payload_hash"]}


async def test_d_approved_plan_revision_and_g_changed_job(sandbox_api, reviewed, monkeypatch):
    original = store.work

    def defer(repo, kind, dedup, due, **kwargs):
        return original(repo, kind, dedup, due + timedelta(minutes=5) if kind == "action" else due, **kwargs)

    monkeypatch.setattr(store, "work", defer)
    async with sandbox_api(("SEND_CLIENT_EMAIL",)) as operator, sandbox_api(who="approver") as approver:
        plan = await create(operator, reviewed())
        approval_path, body = await approval_for(approver, plan)
        assert (await approver.post(approval_path, json=body)).status_code == 200
        ident = await start(operator, plan)
        action = plan["actions"][0]
        revision = await operator.post(f"{PREFIX}/recovery-plans/{plan['id']}/revise", json={
            "expected_version": 1, "proposal": {"actions": [{
                "action_type": "SEND_CLIENT_EMAIL", "finding_id": action["finding_ids"][0],
                "target_id": action["intended_target_id"],
            }]},
        })
        assert revision.status_code == 201, revision.text
        assert (await operator.post(f"{PREFIX}/recovery-plans/{plan['id']}/execute",
                                    json={"expected_version": 1})).status_code == 409
        with session() as db, db.begin():
            row = db.scalar(select(ScheduledWork).where(ScheduledWork.execution_id == ident).with_for_update())
            row.due_at = store.now()
        await poll(operator, f"{PREFIX}/executions/{ident}/actions",
                   lambda rows: rows[0]["reason"] == "plan_version_superseded")
        new_plan = revision.json()
        new_path, new_payload = await approval_for(approver, new_plan)
        assert (await approver.post(new_path, json=new_payload)).status_code == 200
        new_id = await start(operator, new_plan)
        with session() as db, db.begin():
            job = db.get(Job, JOB)
            original_status, original_timestamp = job.status, job.updated_at
            job.status, job.updated_at = "paused", store.now()
            row = db.scalar(select(ScheduledWork).where(ScheduledWork.execution_id == new_id).with_for_update())
            row.due_at = store.now()
        try:
            rows = await poll(operator, f"{PREFIX}/executions/{new_id}/actions",
                              lambda rows: rows[0]["status"] == "blocked")
            assert rows[0]["attempts"] == 0
            assert rows[0]["reason"] in {"current_job_or_sources_changed", "context_or_authority_changed_before_intent"}
        finally:
            with session() as db, db.begin():
                job = db.get(Job, JOB)
                job.status, job.updated_at = original_status, original_timestamp
        assert (await operator.post(f"{PREFIX}/recovery-plans/{new_plan['id']}/cancel")).status_code == 200


async def test_a_c_e_h_fault_after_mcp_commit(sandbox_api, reviewed, monkeypatch):
    original = store.work

    def with_fault(repo, kind, dedup, due, **kwargs):
        if kind == "action" and "action" in kwargs:
            action = kwargs["action"]
            from backend.app.models.entities import RecoveryActionRow
            source = repo.get(RecoveryActionRow, action.action_id)
            if source.document["action_type"] == "CREATE_INTERNAL_TASK":
                kwargs["data"] = {"fault": "exit_after_mcp_success"}
        return original(repo, kind, dedup, due, **kwargs)

    monkeypatch.setattr(store, "work", with_fault)
    async with (sandbox_api(("CREATE_INTERNAL_TASK", "SEND_CLIENT_EMAIL")) as operator,
                sandbox_api(who="approver") as approver, sandbox_api(who="reader") as reader,
                sandbox_api(who="operator", agency=OTHER) as foreign):
        plan = await create(operator, reviewed())
        assert plan["status"] == "awaiting_approval", plan["trace"][-2:]
        assert (await reader.post(f"{PREFIX}/recovery-plans/{plan['id']}/execute",
                                  json={"expected_version": 1})).status_code == 403
        ident = await start(operator, plan)
        assert ident == await start(operator, plan)
        path = f"{PREFIX}/executions/{ident}"
        assert (await foreign.get(f"/agencies/{OTHER}/executions/{ident}")).status_code == 404
        task_key = next(action["idempotency_key"] for action in plan["actions"]
                        if action["action_type"] == "CREATE_INTERNAL_TASK")
        async with asyncio.timeout(30):
            while True:
                with session() as db:
                    committed = db.scalar(select(AuditEvent.id).where(AuditEvent.tenant_id == TENANT,
                        AuditEvent.operation == "create_task", AuditEvent.actor == "execution-worker",
                        AuditEvent.idempotency_key == task_key, AuditEvent.outcome == "succeeded"))
                if committed:
                    break
                await asyncio.sleep(.2)
        rows = (await operator.get(f"{path}/actions")).json()
        assert any(row["status"] == "executing" for row in rows)
        assert not any(row["status"] == "succeeded" for row in rows)
        with session() as db, db.begin():
            row = db.scalar(select(ScheduledWork).where(ScheduledWork.execution_id == ident,
                        ScheduledWork.data["fault"].as_string() == "exit_after_mcp_success").with_for_update())
            row.lease_until = store.now() - timedelta(seconds=1)
            first_token, work_id = row.lease_token, row.id
        rows = await poll(operator, f"{path}/actions", lambda rows: {
                          row["status"] for row in rows} == {"succeeded", "awaiting_approval"})
        task_receipt = next(row["result"] for row in rows if row["status"] == "succeeded")
        assert task_receipt["mcp_audit_id"] == str(committed)
        assert (await operator.get(path)).json()["status"] == "partially_completed"
        assert (await operator.get(f"{path}/verifications")).json() == []
        from backend.app.execution.celery_app import execute_work
        execute_work.apply_async(args=(str(TENANT), str(work_id), str(first_token)))
        approval_path, body = await approval_for(approver, plan)
        approvals = await asyncio.gather(*(approver.post(approval_path, json=body) for _ in range(2)))
        assert sorted(result.status_code for result in approvals) == [200, 409]
        await poll(operator, f"{path}/actions",
                   lambda rows: len(rows) == 2 and all(row["status"] == "succeeded" for row in rows))
        assert (await operator.get(path)).json()["status"] == "waiting_for_verification"
        finding = UUID(plan["verification"][0]["finding_id"])
        observation = record(TENANT, ident, finding, "client_feedback_received")
        assert advance(TENANT, ident) == 1
        await poll(operator, path, lambda result: result["status"] == "resolved")
        verification = (await operator.get(f"{path}/verifications")).json()
        assert any(row["evidence"]["record_id"] == str(observation) for row in verification[0]["evidence"])
        with session() as db:
            assert db.scalar(select(func.count()).select_from(ApprovalConsumption).where(
                ApprovalConsumption.action_run_id.in_(select(SyntheticDelivery.action_run_id)
                .where(SyntheticDelivery.execution_id == ident)))) == 1
            assert db.scalar(select(func.count()).select_from(AuditEvent).where(
                AuditEvent.idempotency_key == task_key, AuditEvent.operation == "create_task",
                AuditEvent.outcome == "succeeded")) == 1
        assert (await approver.post(approval_path.rsplit("/", 1)[0] + "/revoke", json=body)).status_code == 409
        # Close the test plan so it does not reserve this job's communication fingerprint.
        assert (await operator.post(f"{PREFIX}/recovery-plans/{plan['id']}/cancel")).status_code == 200


@pytest.mark.parametrize("health", ["healthy", "paused", "uncertain"])
async def test_f_empty_planning_has_no_review(sandbox_api, reviewed, health):
    from backend.app.models.entities import Investigation

    ident = reviewed(health="healthy" if health == "uncertain" else health)
    if health == "uncertain":
        with session() as db, db.begin():
            source = db.get(Investigation, ident)
            source.result = {**source.result, "health": health, "commitments": [], "contradictions": []}
    async with sandbox_api(("CREATE_INTERNAL_TASK",)) as operator:
        plan = await create(operator, ident)
        assert plan["actions"] == []
        assert (await operator.post(f"{PREFIX}/recovery-plans/{plan['id']}/execute",
                                    json={"expected_version": 1})).status_code == 409


async def test_b_c_independent_findings_bounded_checks_and_retry(sandbox_api, monkeypatch):
    from backend.app.api.main import app
    from backend.app.api.recovery import workflow_factory
    from backend.app.models.entities import RecoveryActionRow
    from backend.app.recovery.workflow import ModelTurn, PlanningWorkflow
    from backend.app.schemas.recovery import PlanProposal
    from backend.tests.test_recovery_integration import ScriptedPlanner
    from scripts.recovery_reviewed_seed import seed

    class IndependentPlanner(ScriptedPlanner):
        async def propose(self, payload, maximum):
            by_category = {row["category"]: row["finding_id"] for row in payload["eligibility"]}
            contact = next(row for row in payload["communication_recipients"] if row["audience"] == "client")
            return ModelTurn(PlanProposal(actions=[
                {"action_type": "CREATE_INTERNAL_NOTE", "finding_id": by_category["client_feedback_delay"]},
                {"action_type": "CREATE_INTERNAL_TASK", "finding_id": by_category["interview_scheduling_delay"]},
                {"action_type": "SEND_CLIENT_EMAIL", "finding_id": by_category["client_feedback_delay"],
                 "target_id": contact["id"]},
            ]), 60, 20)

    original = store.work

    def with_timeouts(repo, kind, dedup, due, **kwargs):
        if kind == "action" and dedup.endswith(":1"):
            source = repo.get(RecoveryActionRow, kwargs["action"].action_id)
            fault = {"CREATE_INTERNAL_NOTE": "timeout_after_mcp_success",
                     "CREATE_INTERNAL_TASK": "timeout_before_mcp"}.get(source.document["action_type"])
            if fault:
                kwargs["data"] = {"fault": fault}
        return original(repo, kind, dedup, due, **kwargs)

    monkeypatch.setattr(store, "work", with_timeouts)
    monkeypatch.setitem(app.dependency_overrides, workflow_factory, lambda: lambda *args, **kwargs:
                        PlanningWorkflow(*args, **kwargs, model_factory=lambda _: IndependentPlanner(())))
    investigation = await seed(AGENCY, 6, ("client_feedback_delay", "interview_scheduling_delay"))
    async with sandbox_api() as operator, sandbox_api(who="approver") as approver:
        plan = await create(operator, investigation)
        assert plan["status"] == "awaiting_approval", plan["trace"][-2:]
        ident = await start(operator, plan)
        path = f"{PREFIX}/executions/{ident}"
        action_rows = await poll(operator, f"{path}/actions", lambda rows: sorted(
            row["status"] for row in rows) == ["awaiting_approval", "succeeded", "succeeded"])
        note = next(row for row in action_rows if row["result"].get("operation") == "create_note")
        task = next(row for row in action_rows if row["result"].get("operation") == "create_task")
        assert note["attempts"] == 1 and note["result"]["mcp_audit_id"]
        assert task["attempts"] == 2
        approval_path, body = await approval_for(approver, plan)
        send = next(row for row in action_rows if row["status"] == "awaiting_approval")
        with session() as db, db.begin():
            pending = db.scalar(select(ScheduledWork).where(ScheduledWork.action_run_id == UUID(send["id"]))
                                .with_for_update())
            from backend.app.execution.outbox import reschedule
            reschedule(pending, store.now() + timedelta(minutes=5))
        assert (await approver.post(approval_path, json=body)).status_code == 200
        assert (await approver.post(approval_path.rsplit("/", 1)[0] + "/revoke", json=body)).status_code == 200
        with session() as db, db.begin():
            pending = db.scalar(select(ScheduledWork).where(ScheduledWork.action_run_id == UUID(send["id"]),
                                  ScheduledWork.status == "pending").with_for_update())
            pending.due_at = store.now()
        await poll(operator, f"{path}/actions", lambda rows: sorted(
            row["status"] for row in rows) == ["blocked", "succeeded", "succeeded"])
        for condition in plan["verification"]:
            record(TENANT, ident, UUID(condition["finding_id"]), "no_response")
        for check in (1, 2):
            assert advance(TENANT, ident) == 2
            observed = await poll(operator, f"{path}/verifications", lambda rows: len(rows) == 2 * check)
            assert all(row["outcome"] == "unresolved" for row in observed)
        status = await poll(operator, path, lambda row: row["followup"].get("status") == "human_review")
        assert status["status"] == "unresolved"
        trace = (await operator.get(f"{path}/trace", params={"limit": 50})).json()
        assert sum(row["event"] == "bounded_reinvestigation_requested" for row in trace) == 1
