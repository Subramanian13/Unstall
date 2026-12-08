import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select

from backend.app.agent.config import AgentSettings, evaluation_clock
from backend.app.agent.evidence import merge_evidence, snapshot
from backend.app.agent.validation import validate_draft
from backend.app.agent.workflow import InvestigationWorkflow, new_state
from backend.app.api.main import app
from backend.app.api.recovery import workflow_factory
from backend.app.core import identity
from backend.app.db.session import session
from backend.app.integrations.mcp_client import SandboxMCPClient, server_urls
from backend.app.models.entities import Activity, Message, RecoveryApproval, Task
from backend.app.recovery.registry import plan_id_for
from backend.app.recovery.workflow import ModelTurn, PlanningWorkflow
from backend.app.repositories.tenant import TenantRepository
from backend.app.schemas.recovery import PlanProposal
from backend.app.services.investigations import create_row, save

pytestmark = pytest.mark.integration
AGENCY = "meridian-search"
OTHER = "copperbyte-staffing"
PREFIX = f"/agencies/{AGENCY}"
JOB = identity.fixture_id(f"{AGENCY}/job/0")


class ScriptedPlanner:
    def __init__(self, actions):
        self.actions = actions

    async def choose(self, payload, tools, maximum):
        assert all(item["function"]["name"] not in {"create_task", "create_note", "send_approved_email"} for item in tools)
        return ModelTurn([{"name": "create_task", "args": {}}, {"name": "search_emails", "args": {}}], 50, 10)

    async def propose(self, payload, maximum):
        finding = next(item for item in payload["eligibility"] if item["outcome"] == "actionable")
        client = next(item for item in payload["communication_recipients"] if item["audience"] == "client")
        return ModelTurn(PlanProposal(actions=[{
            "action_type": kind, "finding_id": finding["finding_id"],
            "target_id": client["id"] if kind == "SEND_CLIENT_EMAIL" else None,
        } for kind in self.actions]), 60, 20)


@pytest.fixture
def sandbox_api(token, monkeypatch):
    real = identity.credentials
    real_creds = real()
    dedicated = {agency: uuid4().hex for agency in identity.AGENCY_SLUGS}
    extra = tuple((secret.encode(), identity.Principal("test-approver", identity.fixture_id(agency),
                                                       frozenset({"read", "approve"})))
                  for agency, secret in dedicated.items())
    monkeypatch.setattr(identity, "credentials", lambda: (*real_creds, *extra))

    def create(actions=(), who="operator", agency=AGENCY):
        if actions:
            app.dependency_overrides[workflow_factory] = lambda: lambda *args, **kwargs: PlanningWorkflow(
                *args, **kwargs, model_factory=lambda _: ScriptedPlanner(actions),
            )
        secret = dedicated[agency] if who == "approver" else token(agency, who)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": f"Bearer {secret}"})
    yield create
    app.dependency_overrides.clear()


@pytest.fixture
async def reviewed(token):
    now = datetime.now(UTC)
    tenant = identity.fixture_id(AGENCY)
    reader = SandboxMCPClient(server_urls(), token(AGENCY))
    reference = evaluation_clock().now()
    observations = []
    for service, tool, args in (
        ("recruitment", "get_job", {"job_id": str(JOB)}),
        ("recruitment", "get_pipeline", {"job_id": str(JOB)}),
        ("communication", "search_emails", {"job_id": str(JOB), "query": "waiting for two panelists"}),
    ):
        result = await reader.call(service, tool, args)
        assert result.records
        observations.extend(snapshot(row, now, tool, uuid4()) for row in result.records)
    company = observations[0].evidence.content["company_id"]
    result = await reader.call("knowledge", "get_client_policy", {"company_id": company})
    observations.extend(snapshot(row, now, "get_client_policy", uuid4()) for row in result.records)

    def persist(health="blocked", status="partial", stale=False, unsupported=False, contradictory=False):
        settings = AgentSettings()
        investigation_id = uuid4()
        state = new_state(investigation_id, tenant, JOB, reference, settings)
        state["evidence"] = merge_evidence([], observations)
        state["risks"] = InvestigationWorkflow.assess(state)
        validated = validate_draft(None, state)
        assert validated["findings"][0]["category"] == "client_feedback_delay"
        if health in {"healthy", "paused"}:
            validated["findings"] = []
        if unsupported:
            validated["findings"][0]["category"] = "missed_recruiter_commitment"
        if contradictory:
            validated["contradictions"] = [{
                "summary": "Conflicting reports on the same feedback packet",
                "evidence": validated["findings"][0]["evidence"][:2],
            }]
        state.update(validated)
        state.update(health=health, status=status, termination_reason="reviewed_test_fixture")
        create_row(tenant, investigation_id, uuid4(), reference, settings, state)
        save(tenant, investigation_id, state, settings)
        if stale:
            from backend.app.models.entities import Investigation
            with session() as db, db.begin():
                TenantRepository(db, tenant).get(Investigation, investigation_id).updated_at = now - timedelta(days=2)
        return investigation_id
    return persist


def recruitment_counts():
    with session() as db:
        return [db.scalar(select(func.count()).select_from(table)) for table in (Task, Activity, Message)]


async def test_payload_bound_approvals_revision_revocation_and_no_writes(sandbox_api, reviewed):
    investigation = reviewed()
    plan_id = plan_id_for(investigation)
    old_counts = recruitment_counts()
    async with sandbox_api(("SEND_CLIENT_EMAIL", "SCHEDULE_VERIFICATION")) as operator, sandbox_api(
        who="approver"
    ) as approver, sandbox_api(who="approver", agency=OTHER) as foreign:
        response = await operator.post(f"{PREFIX}/recovery-plans", json={"investigation_id": str(investigation)})
        assert response.status_code == 201, response.text
        plan = response.json()
        assert plan["status"] == "awaiting_approval", plan
        assert plan["eligibility"][0]["outcome"] == "actionable"  # Partial investigation, supported subset.
        assert len(plan["verification"]) == 1
        assert (await foreign.get(f"/agencies/{OTHER}/recovery-plans/{plan_id}")).status_code == 404
        actions_before = plan["actions"]
        assert any(event["event"] == "tool_blocked" for event in plan["trace"])
        email = next(action for action in plan["actions"] if action["action_type"] == "SEND_CLIENT_EMAIL")
        approval = next(row for row in (await approver.get(f"{PREFIX}/approvals", params={"limit": 50})).json()["records"]
                        if row["action_id"] == email["id"])
        path = f"{PREFIX}/approvals/{approval['id']}"
        payload = {"expected_payload_hash": email["payload_hash"]}
        assert (await operator.post(f"{path}/approve", json=payload)).status_code == 403
        assert (await foreign.post(f"/agencies/{OTHER}/approvals/{approval['id']}/approve", json=payload)).status_code == 404
        assert (await approver.post(f"{path}/approve", json={"expected_payload_hash": "0" * 64})).status_code == 409

        decisions = await asyncio.gather(*(approver.post(f"{path}/approve", json=payload) for _ in range(2)))
        assert sorted(response.status_code for response in decisions) == [200, 409]
        assert (await operator.get(f"{PREFIX}/recovery-plans/{plan_id}")).json()["status"] == "ready_for_execution"
        assert (await approver.post(f"{path}/revoke", json=payload)).json()["status"] == "revoked"
        assert (await approver.post(f"{path}/approve", json=payload)).json()["status"] == "approved"

        revision = await operator.post(f"{PREFIX}/recovery-plans/{plan_id}/revise", json={
            "expected_version": 1, "proposal": {"actions": [{
                "action_type": "PREPARE_EMAIL_DRAFT", "audience": "client", "target_id": email["intended_target_id"],
                "finding_id": email["finding_ids"][0],
            }]}
        })
        assert revision.status_code == 201, revision.text
        revised = revision.json()
        assert revised["version"] == 2 and revised["status"] == "awaiting_approval"
        assert revised["actions"][0]["payload_hash"] != email["payload_hash"]
        historical = (await operator.get(f"{PREFIX}/recovery-plans/{plan_id}", params={"version": 1})).json()
        assert historical["status"] == "superseded" and historical["actions"] == actions_before
        assert (await approver.post(f"{path}/approve", json=payload)).status_code == 409
        current = next(row for row in (await approver.get(f"{PREFIX}/approvals", params={"limit": 50})).json()["records"]
                       if row["action_id"] == revised["actions"][0]["id"])
        assert (await approver.post(f"{PREFIX}/approvals/{current['id']}/reject", json={
            "expected_payload_hash": current["payload_hash"],
        })).json()["status"] == "rejected"
        assert (await operator.get(f"{PREFIX}/recovery-plans/{plan_id}")).json()["status"] == "rejected"
        assert (await operator.post(f"{PREFIX}/recovery-plans/{plan_id}/cancel")).status_code == 409
    assert recruitment_counts() == old_counts


@pytest.mark.parametrize(("options", "reason"), [
    ({"health": "healthy"}, "pipeline_healthy"), ({"health": "paused"}, "pipeline_paused"),
    ({"stale": True}, "investigation_stale"), ({"unsupported": True}, "claim_failed_current_evidence_rules"),
])
async def test_eligibility_abstains_without_a_paid_model(sandbox_api, reviewed, options, reason):
    investigation_id = reviewed(**options)
    async with sandbox_api() as client:
        response = await client.post(f"{PREFIX}/recovery-plans", json={"investigation_id": str(investigation_id)})
        assert response.status_code == 201, response.text
        result = response.json()
        assert result["status"] == "draft" and not result["actions"]
        assert result["model"] is None
        assert reason in result["eligibility"][0]["reasons"]


async def test_duplicate_and_expiry(sandbox_api, reviewed):
    async with sandbox_api(("PREPARE_EMAIL_DRAFT",)) as operator:
        created = (await operator.post(f"{PREFIX}/recovery-plans",
                                      json={"investigation_id": str(reviewed())})).json()
        assert not created["actions"]  # Audience is mandatory for a draft.
    async with sandbox_api(("SEND_CLIENT_EMAIL",)) as operator, sandbox_api(who="approver") as approver:
        first = (await operator.post(f"{PREFIX}/recovery-plans", json={"investigation_id": str(reviewed())})).json()
        assert first["actions"], first
        second = (await operator.post(f"{PREFIX}/recovery-plans", json={"investigation_id": str(reviewed())})).json()
        assert not second["actions"]
        assert "exact_duplicate_active_action" in second["decisions"][0]["reasons"]
        owner = identity.fixture_id(AGENCY)
        with session() as db, db.begin():
            repository = TenantRepository(db, owner)
            approval = repository.find(RecoveryApproval, RecoveryApproval.action_id == UUID(first["actions"][0]["id"]))
            approval.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            identity_ = approval.id
        denied = await approver.post(f"{PREFIX}/approvals/{identity_}/approve",
                                     json={"expected_payload_hash": first["actions"][0]["payload_hash"]})
        assert denied.status_code == 409
        assert (await operator.get(f"{PREFIX}/recovery-plans/{first['id']}")).json()["status"] == "expired"


async def test_contradictions_route_to_human_review_using_no_provider(sandbox_api, reviewed):
    async with sandbox_api() as client:
        response = await client.post(f"{PREFIX}/recovery-plans",
                                     json={"investigation_id": str(reviewed(contradictory=True))})
        assert response.status_code == 201, response.text
        plan = response.json()
        assert plan["eligibility"][0]["outcome"] == "requires_human_review"
        assert [action["action_type"] for action in plan["actions"]] in (["REQUEST_HUMAN_REVIEW"], [])
        assert plan["decisions"][0]["action_type"] == "REQUEST_HUMAN_REVIEW"
        if not plan["actions"]:
            assert "exact_duplicate_active_action" in plan["decisions"][0]["reasons"]
        assert plan["model"] is None
        assert (await client.post(f"{PREFIX}/recovery-plans/{plan['id']}/cancel")).status_code == 200
