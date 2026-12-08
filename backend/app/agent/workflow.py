import json
import logging
from datetime import datetime
from time import monotonic, time
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from backend.app.agent.config import AgentSettings, SystemClock
from backend.app.agent.evidence import merge_evidence, model_evidence, snapshot
from backend.app.agent.hypotheses import VERSION as VALIDATOR_VERSION, track
from backend.app.agent.model import InvestigationModel, ModelUnavailable
from backend.app.agent.prompts import GRAPH_VERSION, MODEL_CONFIG_VERSION, PLAN, SYNTHESIZE, SYSTEM, VERSION
from backend.app.agent.risk import assess_risk
from backend.app.agent.state import InvestigationState
from backend.app.agent.tools import TOOL_SERVER, authorize, fingerprint, function_specs, related_ids, verify_returned_scope
from backend.app.agent.validation import assessment_type, validate_draft
from backend.app.integrations.mcp_client import MCPClientError, SandboxMCPClient
from backend.app.schemas.investigation import DraftFindings, EvidenceSnapshot

logger = logging.getLogger(__name__)
TRANSIENT_MCP = {"timeout", "connection_or_protocol_failure"}
INITIAL = ("get_job", "get_pipeline", "get_tasks", "get_agency_policy", "get_client_policy")
RETRY_LIMIT = 2
CORROBORATION_TOOLS = {"get_activities", "search_emails", "get_email_thread", "list_interviews", "get_interview"}


def new_state(investigation_id, tenant_id, job_id, reference, settings):
    return InvestigationState(
        investigation_id=str(investigation_id), tenant_id=str(tenant_id), job_id=str(job_id),
        reference_time=reference.isoformat(), model=settings.model, prompt_version=VERSION,
        graph_version=GRAPH_VERSION, validator_version=VALIDATOR_VERSION, model_config_version=MODEL_CONFIG_VERSION,
        expires_at=time() + settings.max_runtime_seconds, initial_index=0, risks=[], catalog=[], evidence=[],
        selections=[], pending_tool=None, seen_calls=[], trace=[], remaining_tools=settings.max_tool_calls, iterations=0,
        model_calls=0, repairs=0, input_used=0, output_used=0, uncertain_input=0, uncertain_output=0,
        reserved_input=0, reserved_output=0, draft=None, findings=[], contradictions=[],
        missing_information=[], recommendations=[], validation_errors=[], health="uncertain",
        status="running", termination_reason="", next_node="", retry_node="", recoverable_count=0,
        hypotheses=[], commitments=[], reinvestigated_snapshots=[], reinvestigating=False, no_progress_turns=0,
    )


class InvestigationWorkflow:
    def __init__(self, client: SandboxMCPClient, model: InvestigationModel, settings: AgentSettings):
        self.client = client
        self.model_backend = model
        self.settings = settings
        self.clock = SystemClock()

    def compile(self, checkpointer):
        graph = StateGraph(InvestigationState)
        for node in ("discover", "context", "risk", "prepare", "model", "tools", "execute_tool",
                     "validate", "pause", "finalize"):
            graph.add_node(node, getattr(self, node))
        graph.add_edge(START, "discover")
        graph.add_edge("risk", "prepare")
        graph.add_conditional_edges("discover", self.route, ["context", "pause", "finalize"])
        graph.add_conditional_edges("context", self.route, ["context", "risk", "pause", "finalize"])
        graph.add_conditional_edges("prepare", self.route, ["model", "finalize"])
        graph.add_conditional_edges("model", self.route, ["prepare", "tools", "validate", "pause", "finalize"])
        graph.add_conditional_edges("tools", self.route, ["tools", "execute_tool", "prepare", "finalize"])
        graph.add_conditional_edges("execute_tool", self.route, ["tools", "prepare", "pause", "finalize"])
        graph.add_conditional_edges("validate", self.route, ["prepare", "finalize"])
        graph.add_conditional_edges("pause", self.route, ["discover", "context", "prepare", "tools", "finalize"])
        graph.add_edge("finalize", END)
        return graph.compile(checkpointer=checkpointer)

    @staticmethod
    def route(state):
        return state["next_node"]

    @staticmethod
    def event(state, node, outcome, **metadata):
        logger.info("investigation=%s node=%s outcome=%s tool=%s",
                    state["investigation_id"], node, outcome, metadata.get("tool", "-"))
        return {"trace": [*state["trace"], {"node": node, "outcome": outcome, **metadata}]}

    def finish(self, state, reason, status="partial"):
        return {"next_node": "finalize", "termination_reason": reason, "status": status,
                **self.event(state, "workflow", reason)}

    def recover(self, state, reason, node):
        if state["recoverable_count"] >= RETRY_LIMIT:
            return self.finish(state, reason, "partial" if state["evidence"] else "failed")
        return {
            "status": "recoverable_failure", "termination_reason": reason, "retry_node": node,
            "recoverable_count": state["recoverable_count"] + 1, "next_node": "pause",
        }

    def pause(self, state):
        interrupt({"status": "recoverable_failure", "reason": state["termination_reason"]})
        if time() >= state["expires_at"]:
            return self.finish(state, "runtime_budget_exhausted")
        return {"status": "running", "termination_reason": "", "next_node": state["retry_node"],
                **self.event(state, "resume", "checkpoint_resumed")}

    async def discover(self, state):
        latest = state
        entries = list(state["catalog"])
        already = {TOOL_SERVER[item["name"]] for item in entries}
        for server in self.client.servers:
            if server in already:
                continue
            if time() >= state["expires_at"]:
                return {**self.finish(latest, "runtime_budget_exhausted"), "catalog": entries}
            try:
                catalog = await self.client.discover(server)
                entries.extend(tool.model_dump(mode="json") for tool in catalog if TOOL_SERVER.get(tool.name) == server)
                latest = {**latest, **self.event(latest, "discover", "ok", tool=server)}
            except MCPClientError as error:
                latest = {**latest, **self.event(latest, "discover", error.reason, tool=server)}
                outcome = self.recover(latest, error.reason, "discover") if error.reason in TRANSIENT_MCP else (
                    self.finish(latest, error.reason, "failed")
                )
                return {"trace": latest["trace"], "catalog": entries, **outcome}
        return {"catalog": entries, "trace": latest["trace"], "next_node": "context"}

    async def context(self, state):
        if time() >= state["expires_at"]:
            return self.finish(state, "runtime_budget_exhausted")
        index = state["initial_index"]
        if index >= len(INITIAL):
            return {"next_node": "risk"}
        tool = INITIAL[index]
        candidates = related_ids(state, "company_id", {"jobs"})
        if tool == "get_client_policy" and not candidates:
            return {"initial_index": index + 1, "next_node": "context"}
        args = {"company_id": sorted(candidates)[0]} if tool == "get_client_policy" else {}
        updates, outcome = await self.retrieve(state, tool, args, "initial")
        latest = {**state, **updates}
        if tool == "get_job" and outcome == "not_found":
            return {**updates, **self.finish(latest, "job_not_found", "failed")}
        if outcome in TRANSIENT_MCP:
            return {**updates, **self.recover(latest, outcome, "context")}
        if outcome not in {"ok", "empty", "not_found"} or (tool == "get_job" and outcome != "ok"):
            return {**updates, **self.finish(latest, f"initial_{outcome}", "failed")}
        return {**updates, "initial_index": index + 1, "next_node": "context"}

    def risk(self, state):
        risks = self.assess(state)
        return {"risks": risks, "hypotheses": self.track({**state, "risks": risks}),
                **self.event(state, "risk", "assessed", evidence_count=len(risks))}

    @staticmethod
    def track(state):
        return [item.model_dump(mode="json") for item in track(state)]

    @staticmethod
    def assess(state):
        evidence = [EvidenceSnapshot.model_validate(row) for row in state["evidence"]]
        return [item.model_dump(mode="json") for item in assess_risk(
            evidence, datetime.fromisoformat(state["reference_time"]),
        )]

    def payload(self, state):
        sources = {}
        for event in state["trace"]:
            if event["node"] == "tool":
                sources.setdefault(event["tool"], []).append({key: event[key] for key in (
                    "outcome", "evidence_count", "next_offset", "offset", "strategy"
                ) if key in event})
        risks = {}
        for risk in state["risks"]:
            risks.setdefault(risk["kind"], risk)
        return {
            "reference_time": state["reference_time"], "job_id": state["job_id"],
            "remaining_additional_calls": state["remaining_tools"], "risks": list(risks.values()),
            "hypotheses": [{key: item[key] for key in ("id", "status", "missing", "supporting", "contradictory")}
                           for item in state["hypotheses"]],
            "evidence": model_evidence(state["evidence"], datetime.fromisoformat(state["reference_time"])),
            "prior_tool_outcomes": sources,
            "corroboration_recheck": any(event["node"] == "coverage_recheck" for event in state["trace"]),
            "validation_errors": state["validation_errors"],
            "previous_valid_categories": [finding["category"] for finding in state["findings"]],
        }

    def prepare(self, state):
        if time() >= state["expires_at"]:
            return self.finish(state, "runtime_budget_exhausted")
        reason = state["termination_reason"]
        phase = "repair" if state["validation_errors"] and not state["reinvestigating"] else "plan"
        if phase == "plan" and (reason or state["remaining_tools"] == 0
                                or state["iterations"] >= self.settings.max_iterations):
            phase = "synthesize"
            reason = reason or ("tool_budget_exhausted" if state["remaining_tools"] == 0 else "iteration_budget_exhausted")
        tools = function_specs(state["catalog"]) if phase == "plan" else []
        schema = tools if phase == "plan" else DraftFindings.model_json_schema()
        prompt = PLAN if phase == "plan" else SYNTHESIZE
        # Upper estimate using encoded bytes plus a framing allowance. Actual usage is recorded separately.
        reserve = len((SYSTEM + prompt + json.dumps(self.payload(state)) + json.dumps(schema)).encode()) + 512
        consumed_input = state["input_used"] + state["uncertain_input"]
        consumed_output = state["output_used"] + state["uncertain_output"]
        maximum = min(1300, self.settings.max_output_tokens - consumed_output)
        if reserve + consumed_input > self.settings.max_input_tokens or maximum < 1:
            return self.finish(state, "token_budget_exhausted")
        price = self.settings.cost(reserve + consumed_input, maximum + consumed_output)
        if price is not None and price > self.settings.max_cost_usd:
            return self.finish(state, "estimated_cost_budget_exhausted")
        return {
            "reserved_input": reserve, "reserved_output": maximum, "next_node": "model",
            "termination_reason": reason, "model_calls": state["model_calls"] + 1,
            "iterations": state["iterations"] + int(phase == "plan"),
            "repairs": state["repairs"] + int(phase == "repair"),
            **self.event(state, "model_reserved", "ok", phase=phase),
        }

    async def model(self, state):
        if time() >= state["expires_at"]:
            return self.finish(state, "runtime_budget_exhausted")
        phase = state["trace"][-1]["phase"]
        tools = function_specs(state["catalog"]) if phase == "plan" else []
        started = monotonic()
        try:
            answer = await self.model_backend.respond(phase, self.payload(state), tools, state["reserved_output"])
        except ModelUnavailable as error:
            updates = self.usage(state, None, phase, error.reason, started)
            latest = {**state, **updates}
            if error.transient and (phase != "repair" or state["repairs"] < self.settings.max_repair_attempts):
                return {**updates, **self.recover(latest, error.reason, "prepare")}
            return {**updates, **self.finish(latest, error.reason, "failed" if not state["findings"] else "partial")}
        updates = self.usage(state, answer.usage, phase, answer.outcome, started)
        latest = {**state, **updates}
        if answer.outcome == "model_refusal":
            return {**updates, **self.finish(latest, answer.outcome)}
        if phase != "plan":
            return {**updates, "draft": answer.draft.model_dump(mode="json") if answer.draft else None,
                    "reinvestigating": False, "next_node": "validate"}
        selections = answer.calls or []
        if not selections:
            if (answer.outcome == "ok" and state["remaining_tools"] > 0
                    and state["iterations"] < self.settings.max_iterations
                    and any(risk["kind"] not in {"recorded_pause", "closed_job"} for risk in state["risks"])
                    and not any(event["node"] == "coverage_recheck" or (
                        event["node"] == "tool" and event.get("tool") in CORROBORATION_TOOLS
                        and event["outcome"] == "ok"
                    ) for event in latest["trace"])):
                return {**updates, "next_node": "prepare",
                        **self.event(latest, "coverage_recheck", "corroboration_missing")}
            reason = "ready_to_synthesize" if answer.outcome == "ok" else answer.outcome
            return {**updates, "termination_reason": reason, "next_node": "prepare",
                    "validation_errors": [] if state["reinvestigating"] else state["validation_errors"]}
        return {**updates, "selections": selections[:min(state["remaining_tools"], 3)], "next_node": "tools"}

    def usage(self, state, tokens, phase, outcome, started):
        input_tokens, output_tokens = tokens if tokens is not None else (0, 0)
        return {
            "input_used": state["input_used"] + input_tokens, "output_used": state["output_used"] + output_tokens,
            "uncertain_input": state["uncertain_input"] + (state["reserved_input"] if tokens is None else 0),
            "uncertain_output": state["uncertain_output"] + (state["reserved_output"] if tokens is None else 0),
            "reserved_input": 0, "reserved_output": 0,
            **self.event(state, "model", outcome, phase=phase, input_tokens=input_tokens,
                         output_tokens=output_tokens, estimated_cost_usd=self.settings.cost(*tokens) if tokens else None,
                         context_bytes=state["reserved_input"],
                         duration_ms=int((monotonic() - started) * 1000)),
        }

    async def tools(self, state):
        if time() >= state["expires_at"]:
            return self.finish(state, "runtime_budget_exhausted")
        if not state["selections"] or state["remaining_tools"] <= 0:
            return {"next_node": "prepare"}
        selection, *pending = state["selections"]
        name = selection["name"]
        remaining = state["remaining_tools"] - 1
        updates = {"selections": pending, "remaining_tools": remaining, "next_node": "tools"}
        try:
            arguments = authorize(state, name, selection["args"])
        except ValueError as error:
            return {**updates, **self.event(state, "tool", str(error), phase="additional",
                                          tool=name if name in TOOL_SERVER else "unlisted_tool")}
        key = fingerprint(name, arguments)
        if key in state["seen_calls"]:
            return {**updates, **self.event(state, "tool", "duplicate", phase="additional", tool=name)}
        return {**updates, "pending_tool": {"name": name, "args": arguments}, "next_node": "execute_tool"}

    async def execute_tool(self, state):
        if time() >= state["expires_at"]:
            return self.finish(state, "runtime_budget_exhausted")
        selection = state["pending_tool"]
        name, arguments = selection["name"], selection["args"]
        result, outcome = await self.retrieve(state, name, arguments, "additional")
        merged = {"pending_tool": None, "next_node": "tools", **result}
        if outcome in TRANSIENT_MCP:
            if state["remaining_tools"] > 0:
                merged["selections"] = [selection, *state["selections"]]
                return {**merged, **self.recover({**state, **merged}, outcome, "tools")}
            return {**merged, **self.finish({**state, **merged}, "tool_budget_exhausted")}
        merged["seen_calls"] = [*state["seen_calls"], fingerprint(name, arguments)]
        merged["risks"] = self.assess({**state, **merged})
        merged["hypotheses"] = self.track({**state, **merged})
        merged["no_progress_turns"] = 0 if len(merged["evidence"]) > len(state["evidence"]) else (
            state["no_progress_turns"] + 1
        )
        if merged["no_progress_turns"] >= 3:
            merged.update(selections=[], termination_reason="no_meaningful_progress", next_node="prepare")
        recent_searches = [event for event in merged["trace"]
                           if event.get("tool") in {"search_emails", "search_playbooks"} and "call_id" in event]
        if len(recent_searches) >= 3 and all(event["outcome"] == "empty" for event in recent_searches[-3:]):
            merged.update(selections=[], termination_reason="repeated_empty_searches", next_node="prepare")
        return merged

    async def retrieve(self, state, name, arguments, phase):
        call_id = uuid4()
        started = monotonic()
        evidence = []
        offset = None
        try:
            arguments = authorize(state, name, arguments)
            result = await self.client.call(TOOL_SERVER[name], name, arguments)
            evidence = verify_returned_scope(state, name, arguments, result.records)
            offset = result.next_offset
            outcome = "empty" if result.status == "ok" and not evidence else result.status
        except MCPClientError as error:
            outcome = error.reason
        except (ValueError, KeyError, TypeError):
            outcome = "invalid_evidence_or_arguments"
        observed_at = self.clock.now()
        return {
            "evidence": merge_evidence(state["evidence"], [
                snapshot(row, observed_at, name, call_id) for row in evidence
            ]),
            **self.event(state, "tool", outcome, phase=phase, tool=name, call_id=str(call_id),
                         evidence_count=len(evidence), next_offset=offset,
                         offset=arguments.get("offset", 0),
                         strategy=("literal" if arguments.get("query") else "recent") if name == "search_emails" else "record",
                         duration_ms=int((monotonic() - started) * 1000)),
        }, outcome

    def validate(self, state):
        validated = validate_draft(state["draft"], state)
        errors = validated["validation_errors"]
        failure_types = {assessment_type(error) for error in errors}
        event = self.event(state, "validate", "repair_needed" if errors else "ok",
                           failure_types=sorted(failure_types),
                           evidence_count=len(validated["findings"]))
        size = len(state["evidence"])
        prior = state["reinvestigated_snapshots"]
        retrieval_needed = failure_types & {"missing_evidence", "contradiction"}
        if (retrieval_needed and not state["termination_reason"].endswith("_exhausted")
                and len(prior) < 2 and size not in prior and state["remaining_tools"] > 0
                and state["iterations"] < self.settings.max_iterations):
            return {**validated, "reinvestigating": True, "reinvestigated_snapshots": [*prior, size],
                    "termination_reason": "", "next_node": "prepare",
                    **self.event({**state, **event}, "reinvestigate", "seek_corroboration")}
        if errors and not retrieval_needed and state["repairs"] < self.settings.max_repair_attempts:
            return {**validated, **event, "next_node": "prepare"}
        existing = state["termination_reason"]
        bounded = existing.endswith("_exhausted")
        if errors or bounded:
            status = "partial"
            reason = existing if bounded else "validation_incomplete"
        else:
            status = "completed"
            reason = "conflicting_evidence" if validated["contradictions"] else {
                "healthy": "healthy_pipeline", "paused": "recorded_pause",
                "blocked": "confirmed_findings", "uncertain": "insufficient_evidence",
            }[validated["health"]]
        return {**validated, **event, "status": status, "termination_reason": reason, "next_node": "finalize"}

    def finalize(self, state):
        return self.event(state, "finalize", state["termination_reason"], evidence_count=len(state["evidence"]))
