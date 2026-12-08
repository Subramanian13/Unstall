import asyncio
import logging
import os
from datetime import UTC, datetime
from time import time
from uuid import UUID, uuid4

from langgraph.types import Command
from langsmith import Client, tracing_context
from starlette.concurrency import run_in_threadpool

from backend.app.agent.checkpoints import checkpoint_saver, execution_lock
from backend.app.agent.config import AgentSettings, evaluation_clock, settings_from_environment
from backend.app.agent.evidence import snapshot
from backend.app.agent.hypotheses import VERSION as VALIDATOR_VERSION
from backend.app.agent.model import ModelUnavailable, OpenAIInvestigator
from backend.app.agent.prompts import GRAPH_VERSION, MODEL_CONFIG_VERSION, VERSION
from backend.app.agent.workflow import InvestigationWorkflow, new_state
from backend.app.core.identity import Principal, investigation_reader
from backend.app.db.session import session
from backend.app.integrations.mcp_client import MCPClientError, SandboxMCPClient, server_urls
from backend.app.models.entities import Investigation
from backend.app.repositories.tenant import TenantRepository
from backend.app.schemas.investigation import InvestigationMetrics, InvestigationResult

logger = logging.getLogger(__name__)
VERSIONS = {"prompt_version": VERSION, "graph_version": GRAPH_VERSION,
            "validator_version": VALIDATOR_VERSION, "model_config_version": MODEL_CONFIG_VERSION}


def check_versions(state):
    if any(state.get(key) != version for key, version in VERSIONS.items()):
        raise InvestigationError(409, "checkpoint_version_mismatch")


class InvestigationError(RuntimeError):
    def __init__(self, status: int, reason: str):
        self.status = status
        self.reason = reason
        super().__init__(reason)


def get_investigation(tenant_id: UUID, investigation_id: UUID):
    with session() as db:
        row = TenantRepository(db, tenant_id).get(Investigation, investigation_id)
        if row is None:
            raise InvestigationError(404, "investigation_not_found")
        return row


def list_investigations(tenant_id, limit, offset):
    with session() as db:
        rows, next_offset = TenantRepository(db, tenant_id).page(
            Investigation, limit=limit, offset=offset, order=(Investigation.created_at.desc(),),
        )
        return {"records": [{"id": row.id, "job_id": row.job_id, "status": row.status,
                             "reference_time": row.reference_time, "created_at": row.created_at,
                             "updated_at": row.updated_at, "health": row.result["health"],
                             "finding_count": len(row.result["findings"]), "model": ("scripted-demo" if row.initial_state.get("demo_scripted")
                                       else row.settings.get("model"))}
                            for row in rows], "next_offset": next_offset}


def create_row(tenant_id, investigation_id, thread_id, reference, settings, initial):
    with session() as db, db.begin():
        TenantRepository(db, tenant_id).add(
            Investigation, id=investigation_id, thread_id=thread_id, job_id=UUID(initial["job_id"]),
            reference_time=reference, status="running", updated_at=datetime.now(UTC),
            settings=settings.model_dump(mode="json"), initial_state=initial,
            result=project(initial, settings).model_dump(mode="json"), evidence=initial["evidence"],
            trace=initial["trace"],
        )


def save(tenant_id, investigation_id, state, settings):
    result = project(state, settings)
    with session() as db, db.begin():
        row = TenantRepository(db, tenant_id).get(Investigation, investigation_id)
        if row is None:
            raise InvestigationError(404, "investigation_not_found")
        row.status = result.status
        row.updated_at = datetime.now(UTC)
        row.result = result.model_dump(mode="json")
        row.evidence = state["evidence"]
        row.trace = state["trace"]
    return result


def project(state, settings):
    events = state["trace"]
    initial = sum(event["node"] == "tool" and event.get("phase") == "initial" for event in events)
    additional = sum(event.get("phase") == "additional" and "call_id" in event for event in events)
    discovery = sum(event["node"] == "discover" for event in events)
    incomplete = bool(state["uncertain_input"] or state["reserved_input"])
    cost = None if incomplete else settings.cost(state["input_used"], state["output_used"])
    metrics = InvestigationMetrics(
        initial_tool_calls=initial, discovery_calls=discovery, tool_calls=additional,
        iterations=state["iterations"], repairs=state["repairs"], model_calls=state["model_calls"],
        input_tokens=state["input_used"], output_tokens=state["output_used"], usage_complete=not incomplete,
        estimated_cost_usd=cost, duration_ms=max(0, int(
            (time() - state["expires_at"] + settings.max_runtime_seconds) * 1000
        )),
    )
    return InvestigationResult(
        id=state["investigation_id"], job_id=state["job_id"], reference_time=state["reference_time"],
        status=state["status"], health=state["health"], termination_reason=state["termination_reason"],
        risks=state["risks"], hypotheses=state.get("hypotheses", []), commitments=state.get("commitments", []),
        findings=state["findings"], contradictions=state["contradictions"],
        missing_information=state["missing_information"], recommendations=state["recommendations"],
        validation_errors=state["validation_errors"], metrics=metrics,
    )


class InvestigationService:
    def __init__(self, model_factory=OpenAIInvestigator):
        self.model_factory = model_factory

    def workflow(self, principal, settings, client=None):
        try:
            if client is None:
                client = SandboxMCPClient(server_urls(), investigation_reader(principal.tenant_id))
            return InvestigationWorkflow(client, self.model_factory(settings), settings)
        except LookupError:
            raise InvestigationError(503, "reader_credential_unavailable") from None
        except ModelUnavailable as error:
            raise InvestigationError(503, error.reason) from None

    async def start(self, principal: Principal, job_id: UUID, reference_time: datetime | None):
        settings = settings_from_environment()
        reference = evaluation_clock(reference_time).now()
        investigation_id, thread_id = uuid4(), uuid4()
        initial = new_state(investigation_id, principal.tenant_id, job_id, reference, settings)
        started = time()
        try:
            client = SandboxMCPClient(server_urls(), investigation_reader(principal.tenant_id))
            async with asyncio.timeout(max(0.001, initial["expires_at"] - time())):
                job = await client.call("recruitment", "get_job", {"job_id": str(job_id)})
        except (TimeoutError, MCPClientError, LookupError):
            raise InvestigationError(503, "recruitment_context_unavailable") from None
        if job.status == "not_found":
            raise InvestigationError(404, "job_not_found")
        if job.status != "ok" or len(job.records) != 1:
            raise InvestigationError(503, "recruitment_context_unavailable")
        record = job.records[0]
        if record.record_id != job_id or record.evidence_id != f"recruitment:jobs:{job_id}":
            raise InvestigationError(503, "recruitment_context_invalid")
        call_id = uuid4()
        initial.update(
            initial_index=1,
            evidence=[snapshot(record, datetime.now(UTC), "get_job", call_id).model_dump(mode="json")],
            trace=[{"node": "initialize", "outcome": "created"}, {
                "node": "tool", "tool": "get_job", "phase": "initial", "outcome": "ok", "call_id": str(call_id),
                "evidence_count": 1, "duration_ms": int((time() - started) * 1000),
            }],
        )
        workflow = self.workflow(principal, settings, client)
        async with execution_lock(investigation_id) as locked:
            if not locked:
                raise InvestigationError(409, "investigation_already_running")
            await run_in_threadpool(create_row, principal.tenant_id, investigation_id, thread_id,
                                    reference, settings, initial)
            return await self.run(principal, initial, thread_id, settings, workflow, resume=False)

    async def resume(self, principal: Principal, investigation_id: UUID):
        await run_in_threadpool(get_investigation, principal.tenant_id, investigation_id)
        async with execution_lock(investigation_id) as locked:
            if not locked:
                raise InvestigationError(409, "investigation_already_running")
            row = await run_in_threadpool(get_investigation, principal.tenant_id, investigation_id)
            if row.status not in {"running", "recoverable_failure"}:
                raise InvestigationError(409, "investigation_not_resumable")
            check_versions(row.initial_state)
            settings = AgentSettings.model_validate(row.settings)
            workflow = self.workflow(principal, settings)
            return await self.run(principal, row.initial_state, row.thread_id, settings, workflow, resume=True)

    async def run(self, principal, initial, thread_id, settings, workflow, resume):
        investigation_id = UUID(initial["investigation_id"])
        config = {"configurable": {"thread_id": str(thread_id)}, "recursion_limit": 200}
        state = initial
        try:
            with tracing_context(enabled=False):
                async with checkpoint_saver() as saver:
                    graph = workflow.compile(saver)
                    checkpoint = await graph.aget_state(config) if resume else None
                    graph_input = initial
                    if checkpoint and checkpoint.values:
                        state = checkpoint.values
                        if (state["tenant_id"] != str(principal.tenant_id)
                                or state["investigation_id"] != str(investigation_id)
                                or state["job_id"] != initial["job_id"]):
                            raise InvestigationError(409, "checkpoint_scope_mismatch")
                        check_versions(state)
                        graph_input = Command(resume=True) if checkpoint.interrupts else None
                        if checkpoint.next == ("model",) and not checkpoint.interrupts:
                            # A model call could have been billed before the process lost its checkpoint.
                            await graph.aupdate_state(config, {
                                "uncertain_input": state["uncertain_input"] + state["reserved_input"],
                                "uncertain_output": state["uncertain_output"] + state["reserved_output"],
                                "reserved_input": 0, "reserved_output": 0, "next_node": "prepare",
                            }, as_node="model")
                        elif checkpoint.next == ("execute_tool",) and state.get("pending_tool"):
                            pending = state["pending_tool"]
                            await graph.aupdate_state(config, {
                                "pending_tool": None, "next_node": "tools",
                                "trace": [*state["trace"], {
                                    "node": "tool", "phase": "additional", "tool": pending["name"],
                                    "outcome": "interrupted_outcome_unknown", "call_id": str(uuid4()),
                                }],
                            }, as_node="execute_tool")
                    if not (checkpoint and checkpoint.values and not checkpoint.next):
                        remaining = initial["expires_at"] - time()
                        try:
                            async with asyncio.timeout(max(0, remaining)):
                                await graph.ainvoke(graph_input, config, durability="sync")
                        except TimeoutError:
                            latest = await graph.aget_state(config)
                            state = {**state, **latest.values}
                            state.update(status="partial", termination_reason="runtime_budget_exhausted")
                        else:
                            state = (await graph.aget_state(config)).values
        except InvestigationError:
            raise
        except Exception as error:
            logger.error("investigation=%s workflow_failure=%s", investigation_id, type(error).__name__)
            state = {**state, "status": "recoverable_failure", "termination_reason": "checkpoint_or_workflow_failure"}
        result = await run_in_threadpool(save, principal.tenant_id, investigation_id, state, settings)
        await self.trace_summary(result, settings)
        return result

    @staticmethod
    async def trace_summary(result, settings):
        if os.getenv("UNSTALL_AGENT_LANGSMITH", "").lower() != "true" or not os.getenv("LANGSMITH_API_KEY"):
            return
        now = datetime.now(UTC)
        try:
            async with asyncio.timeout(3):
                await run_in_threadpool(
                    lambda: Client(api_url="https://api.smith.langchain.com", timeout_ms=2000).create_run(
                        name="unstall-investigation", run_type="chain",
                        project_name=os.getenv("LANGSMITH_PROJECT", "unstall-sandbox"),
                        inputs={"model": settings.model, "prompt_version": VERSION},
                        outputs={"status": result.status, "termination_reason": result.termination_reason,
                                 "metrics": result.metrics.model_dump(mode="json")},
                        start_time=now, end_time=now,
                    )
                )
        except Exception:
            logger.warning("investigation_trace_delivery_failed")
