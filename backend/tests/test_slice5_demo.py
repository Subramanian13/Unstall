"""Demo cases with scripted model turns and real Compose MCP, PostgreSQL, Redis and Celery."""
import json
import os
from time import monotonic
from uuid import UUID

import pytest

from backend.app.api.investigations import service
from backend.app.api.main import app
from backend.app.api.recovery import workflow_factory
from backend.app.core.identity import fixture_id
from backend.app.db.session import session
from backend.app.execution import store
from backend.app.execution.verification import EXPECTED
from backend.app.models.entities import Job
from backend.app.recovery.workflow import ModelTurn, PlanningWorkflow
from backend.app.schemas.recovery import PlanProposal
from backend.app.services.investigations import InvestigationService
from backend.tests.test_execution_integration import poll
from backend.tests.test_investigations import draft, plan, reply
from backend.tests.test_recovery_integration import sandbox_api
from scripts.demo import REGRESSIONS, SCENARIOS
from scripts.execution_simulator import advance, record

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    os.getenv("UNSTALL_SLICE5_DEMO_TEST") != "1", reason="requires a freshly seeded Slice 5 demo Compose project",
)]


class FixtureInvestigator:
    def __init__(self, health):
        self.health = health
        self.reads_requested = False

    async def respond(self, phase, payload, tools, max_output):
        if phase == "plan":
            if not self.reads_requested:
                self.reads_requested = True
                return plan(("search_emails", {}), ("list_interviews", {}), ("get_activities", {}))
            return plan()
        return reply(draft(self.health))


class FixturePlanner:
    def __init__(self, case):
        self.case = case

    async def choose(self, payload, tools, maximum):
        return ModelTurn([], 1, 1)

    async def propose(self, payload, maximum):
        findings = [item for item in payload["eligibility"] if item["outcome"] == "actionable"]
        actions = [{"action_type": "CREATE_INTERNAL_NOTE" if self.case == "B" else "CREATE_INTERNAL_TASK",
                    "finding_id": row["finding_id"]} for row in findings]
        if self.case == "A":
            recipient = next(item for item in payload["communication_recipients"] if item["audience"] == "client")
            actions.append({"action_type": "SEND_CLIENT_EMAIL", "finding_id": findings[0]["finding_id"],
                            "target_id": recipient["id"], "depends_on": [0]})
        if self.case == "C":
            actions[1]["depends_on"] = [0]
        return ModelTurn(PlanProposal(actions=actions), 1, 1)


def install(monkeypatch, name, health):
    monkeypatch.setitem(app.dependency_overrides, service, lambda: InvestigationService(
        lambda _: FixtureInvestigator(health)))
    monkeypatch.setitem(app.dependency_overrides, workflow_factory, lambda: lambda *args, **kw:
                        PlanningWorkflow(*args, **kw, model_factory=lambda _: FixturePlanner(name)))


async def create_case(operator, prefix, ident):
    result = await operator.post(prefix + "/investigations", json={"job_id": str(ident)})
    assert result.status_code == 201, result.text
    investigation = result.json()
    result = await operator.post(prefix + "/recovery-plans", json={"investigation_id": investigation["id"]})
    assert result.status_code == 201, result.text
    return investigation, result.json()


def emit(row):
    print("SLICE5_RESULT " + json.dumps(row), flush=True)


@pytest.mark.parametrize("name", list(SCENARIOS))
async def test_final_demonstration(sandbox_api, name, monkeypatch):
    started = monotonic()
    agency, index, expected = SCENARIOS[name]
    prefix, tenant = f"/agencies/{agency}", fixture_id(agency)
    job_id = fixture_id(f"{agency}/job/{index}")
    install(monkeypatch, name, "healthy" if name == "E" else "blocked")
    report = {"mode": "scripted", "case": name, "findings": expected, "operator_plan_revisions": 0, "approvals": 0}
    async with (sandbox_api(agency=agency) as operator, sandbox_api(agency=agency, who="approver") as approver):
        investigation, recovery = await create_case(operator, prefix, job_id)
        assert sorted(row["category"] for row in investigation["findings"]) == sorted(expected), investigation
        report.update(investigation_id=investigation["id"], investigation_metrics=investigation["metrics"],
                      plan_id=recovery["id"], plan_status=recovery["status"],
                      plan_trace=recovery["trace"], planned_actions=recovery["actions"])
        if name == "B":
            overdue = next(item for item in investigation["commitments"] if item["outcome"] == "explicitly_missed")
            assert overdue["created_at"] < overdue["promised_deadline"] < overdue["observation_at"]
            report["overdue_commitment"] = overdue
        if name == "E":
            assert investigation["health"] == "healthy"
            assert recovery["actions"] == []
            emit({**report, "seconds": round(monotonic() - started, 3)})
            return
        if name in {"A", "C"}:
            assert all(not action["dependencies"] for action in recovery["actions"])
            assert any(row["event"] == "dependency_repaired" for row in recovery["trace"])
        if name == "F":
            assert recovery["actions"], recovery["trace"]
            page = (await approver.get(prefix + "/approvals")).json()
            for action in recovery["actions"]:
                if not action["approval"]["required"]:
                    continue
                req = next(row for row in page["records"] if row["action_id"] == action["id"])
                approval = await approver.post(f"{prefix}/approvals/{req['id']}/approve",
                                               json={"expected_payload_hash": action["payload_hash"]})
                assert approval.status_code == 200
                report["approvals"] += 1
            with session() as db, db.begin():
                job = db.get(Job, job_id)
                job.status, job.updated_at = "paused", store.now()
        result = await operator.post(f"{prefix}/recovery-plans/{recovery['id']}/execute", json={"expected_version": 1})
        assert result.status_code == 202, result.text
        ident = UUID(result.json()["id"])
        path = f"{prefix}/executions/{ident}"
        if name == "A":
            actions = await poll(operator, path + "/actions", lambda rows: {row["status"] for row in rows}
                                 == {"succeeded", "awaiting_approval"})
            assert next(row for row in actions if row["status"] == "succeeded")["result"]["operation"] == "create_task"
            page = (await approver.get(prefix + "/approvals")).json()
            send = next(action for action in recovery["actions"] if action["action_type"] == "SEND_CLIENT_EMAIL")
            request = next(row for row in page["records"] if row["action_id"] == send["id"])
            approved = await approver.post(f"{prefix}/approvals/{request['id']}/approve",
                                           json={"expected_payload_hash": send["payload_hash"]})
            assert approved.status_code == 200
            report["approvals"] = 1
        actions = await poll(operator, path + "/actions", lambda rows: all(
            row["status"] in {"succeeded", "blocked", "failed", "outcome_unknown"} for row in rows))
        report.update(execution_id=str(ident), action_results=actions)
        if name == "F":
            assert all(row["status"] == "blocked" and row["attempts"] == 0 and not row["result"] for row in actions)
            report["execution"] = (await operator.get(path)).json()
            report["execution_trace"] = (await operator.get(path + "/trace")).json()
            emit({**report, "seconds": round(monotonic() - started, 3)})
            return
        assert all(row["status"] == "succeeded" for row in actions)
        if name == "A":
            assert any(row["result"].get("response_status") == "simulated_only" for row in actions)
        assert (await operator.get(path)).json()["status"] == "waiting_for_verification"
        schedule = (await operator.get(path + "/verification-schedule")).json()
        assert len(schedule) == len(expected)
        for condition in recovery["verification"]:
            category = next(item["category"] for item in recovery["eligibility"]
                            if item["finding_id"] == condition["finding_id"])
            record(tenant, ident, UUID(condition["finding_id"]), "no_response" if name == "D" else EXPECTED[category])
        for step in range(1, 3 if name == "D" else 2):
            assert advance(tenant, ident) == len(expected)
            runs = await poll(operator, path + "/verifications", lambda rows: len(rows) >= step * len(expected))
        final = await poll(operator, path, lambda row: row["status"] == ("unresolved" if name == "D" else "resolved"))
        expected_outcome = "unresolved" if name == "D" else "resolved"
        assert all(run["outcome"] == expected_outcome for run in runs)
        if name == "D":
            final = await poll(operator, path, lambda row: row["followup"].get("status") == "human_review")
        trace = (await operator.get(path + "/trace", params={"limit": 50})).json()
        report.update(execution=final, outcomes=[{"finding_id": row["finding_id"], "outcome": row["outcome"],
                                                 "attempt": row["attempt"]} for row in runs], execution_trace=trace)
        emit({**report, "seconds": round(monotonic() - started, 3)})


async def test_regression_predeadline_nonreceipt_fails_full_path(sandbox_api, monkeypatch):
    agency, index, _ = REGRESSIONS["predeadline"]
    prefix = f"/agencies/{agency}"
    install(monkeypatch, "predeadline", "uncertain")
    async with sandbox_api(agency=agency) as operator:
        investigation, recovery = await create_case(operator, prefix, fixture_id(f"{agency}/job/{index}"))
        assert investigation["findings"] == []
        assert any("nonreceipt_before_verified_deadline" in item["ambiguity"]
                   and item["promised_deadline"] is not None for item in investigation["commitments"])
        assert all(item["outcome"] != "explicitly_missed" for item in investigation["commitments"])
        assert not any(action["action_type"] != "REQUEST_HUMAN_REVIEW" for action in recovery["actions"])
        response = await operator.post(f"{prefix}/recovery-plans/{recovery['id']}/execute", json={"expected_version": 1})
        if response.status_code == 202:
            actions = await poll(operator, f"{prefix}/executions/{response.json()['id']}/actions",
                                 lambda rows: all(row["status"] == "succeeded" for row in rows))
            assert all(row["result"]["operation"] == "REQUEST_HUMAN_REVIEW" for row in actions)
        else:
            assert response.status_code == 409
        emit({"case": "predeadline", "mode": "scripted_regression", "investigation": investigation["id"],
              "hypotheses": investigation["hypotheses"], "execute_http": response.status_code})


async def test_console_aggregation_authorization(sandbox_api):
    async with (sandbox_api(who="reader") as reader, sandbox_api(who="reader", agency="shiftbridge-contracts") as other,
                sandbox_api(who="execution-worker") as executor):
        allowed = await reader.get("/agencies/meridian-search/command-centre")
        assert allowed.status_code == 200 and allowed.json()["active_jobs"] > 0
        assert (await other.get("/agencies/meridian-search/command-centre")).status_code == 404
        assert (await executor.get("/agencies/meridian-search/command-centre")).status_code == 401
        centre = allowed.json()
        assert centre["at_risk_jobs"] >= len(centre["at_risk"])
        assert centre["verified_resolutions"] == centre["executions_by_status"].get("resolved", 0)
        assert all(row["investigation_id"] for row in centre["at_risk"])
