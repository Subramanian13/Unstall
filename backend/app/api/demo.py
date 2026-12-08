"""Explicit local demo controls. These routes are absent from the MCP tool catalog."""
import os
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from backend.app.agent.model import ModelReply
from backend.app.api.auth import Authenticated, require_scope, tenant_for_path
from backend.app.api.recovery import storage_call
from backend.app.core.identity import fixture_id
from backend.app.db.session import session
from backend.app.execution import store
from backend.app.execution.verification import EXPECTED
from backend.app.models.entities import Investigation, Job
from backend.app.recovery import registry
from backend.app.recovery.workflow import ModelTurn, PlanningWorkflow
from backend.app.schemas.investigation import DraftFindings
from backend.app.schemas.recovery import PlanProposal
from backend.app.services.investigations import InvestigationError, InvestigationService
from scripts.demo import SCENARIOS
from scripts.execution_simulator import advance, record

router = APIRouter(prefix="/agencies/{agency_slug}/demo", tags=["Local demo"])


class PreparedScenario(BaseModel):
    investigation_id: UUID
    plan_id: UUID
    version: int


class Observation(BaseModel):
    finding_id: UUID
    kind: str


class ObservationResult(BaseModel):
    observation_id: UUID


class AdvanceResult(BaseModel):
    checks_queued: int


SCENARIO_LABELS = {
    "A": "Client feedback recovery", "B": "Missed recruiter commitment",
    "C": "Multiple independent blockers", "D": "No response",
    "E": "Healthy pipeline", "F": "Stale context",
}


def enabled():
    return os.getenv("UNSTALL_DEMO_SANDBOX") == "1"


def authorize(agency_slug, principal):
    if not enabled():
        raise HTTPException(404, "demo_unavailable")
    tenant_for_path(agency_slug, principal)
    require_scope(principal, "write")


class DemoInvestigator:
    def __init__(self, key):
        self.health = "healthy" if key == "E" else "blocked"
        self.tools = ("list_interviews",) if key == "E" else (
            ("search_emails", "list_interviews") if key == "C" else ("search_emails",)
        )
        self.read = False

    async def respond(self, phase, payload, tools, max_output):
        if phase == "plan":
            calls = [] if self.read else [{"name": name, "args": {}} for name in self.tools]
            self.read = True
            return ModelReply(calls=calls, usage=(0, 0))
        return ModelReply(draft=DraftFindings(health=self.health, findings=[], contradictions=[],
                                               missing_information=[], recommendations=[]), usage=(0, 0))


class DemoPlanner:
    def __init__(self, key):
        self.key = key

    async def choose(self, context, tools, max_output):
        return ModelTurn([], 0, 0)

    async def propose(self, context, max_output):
        findings = [row for row in context["eligibility"] if row["outcome"] == "actionable"]
        actions = [{"action_type": "CREATE_INTERNAL_NOTE" if self.key == "B" else "CREATE_INTERNAL_TASK",
                    "finding_id": row["finding_id"]} for row in findings]
        if self.key == "A" and findings:
            contact = next((row for row in context["communication_recipients"] if row["audience"] == "client"), None)
            if contact:
                actions.append({"action_type": "SEND_CLIENT_EMAIL", "finding_id": findings[0]["finding_id"],
                                "target_id": contact["id"]})
        return ModelTurn(PlanProposal(actions=actions), 0, 0)


@router.get("/scenarios", response_model=dict[str, str])
def scenarios(agency_slug: str, principal: Authenticated):
    authorize(agency_slug, principal)
    return {key: SCENARIO_LABELS[key] for key, value in SCENARIOS.items() if value[0] == agency_slug}


@router.post("/scenarios/{key}/prepare", response_model=PreparedScenario, status_code=201)
async def prepare(agency_slug: str, key: str, principal: Authenticated):
    authorize(agency_slug, principal)
    if key not in SCENARIOS or SCENARIOS[key][0] != agency_slug:
        raise HTTPException(404, "scenario_not_found")
    job_id = fixture_id(f"{agency_slug}/job/{SCENARIOS[key][1]}")
    service = InvestigationService(lambda _: DemoInvestigator(key))
    try:
        investigation = await service.start(principal, job_id, None)
        if investigation.status == "recoverable_failure":
            investigation = await service.resume(principal, investigation.id)
    except InvestigationError as error:
        raise HTTPException(error.status, error.reason) from None
    if investigation.status not in {"partial", "completed"}:
        raise HTTPException(503, "demo_investigation_unavailable")
    def mark_scripted():
        with session() as db, db.begin():
            row = registry.get(store.scoped(db, principal.tenant_id), Investigation, investigation.id)
            row.initial_state = {**row.initial_state, "demo_scripted": True}

    await run_in_threadpool(storage_call, mark_scripted)
    source = await run_in_threadpool(storage_call, registry.fetch_investigation, principal, investigation.id)
    plan_id = registry.plan_id_for(source.id)
    fingerprints = await run_in_threadpool(storage_call, registry.active_fingerprints, principal, job_id, plan_id)
    workflow = PlanningWorkflow(principal, plan_id, 1, job_id, fingerprints, model_factory=lambda _: DemoPlanner(key))
    plan = (await workflow.run(source)).model_copy(update={"model": "scripted-demo"})
    await run_in_threadpool(storage_call, registry.create_version, principal, plan, None)
    return PreparedScenario(investigation_id=investigation.id, plan_id=plan_id, version=plan.version)


@router.post("/pause-fixture", status_code=204)
def pause_fixture(agency_slug: str, principal: Authenticated):
    authorize(agency_slug, principal)
    agency, index, _ = SCENARIOS["F"]
    if agency_slug != agency:
        raise HTTPException(404, "scenario_not_found")
    with session() as db, db.begin():
        job = registry.get(store.scoped(db, principal.tenant_id), Job, fixture_id(f"{agency}/job/{index}"))
        job.status, job.updated_at = "paused", store.now()


@router.get("/observation-kinds", response_model=list[str])
def observation_kinds(agency_slug: str, principal: Authenticated):
    authorize(agency_slug, principal)
    return sorted(set(EXPECTED.values()) | {"no_response", "contradictory_response", "late_response"})


@router.post("/executions/{execution_id}/observe", response_model=ObservationResult)
def observe(agency_slug: str, execution_id: UUID, body: Observation, principal: Authenticated):
    authorize(agency_slug, principal)
    try:
        ident = storage_call(record, principal.tenant_id, execution_id, body.finding_id, body.kind)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    return ObservationResult(observation_id=ident)


@router.post("/executions/{execution_id}/advance", response_model=AdvanceResult)
def advance_clock(agency_slug: str, execution_id: UUID, principal: Authenticated):
    authorize(agency_slug, principal)
    return AdvanceResult(checks_queued=storage_call(advance, principal.tenant_id, execution_id))
