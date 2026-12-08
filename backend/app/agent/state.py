from typing import NotRequired, TypedDict

from backend.app.schemas.investigation import WorkflowStatus


class TraceEvent(TypedDict):
    node: str
    outcome: str
    tool: NotRequired[str]
    phase: NotRequired[str]
    call_id: NotRequired[str]
    duration_ms: NotRequired[int]
    evidence_count: NotRequired[int]
    next_offset: NotRequired[int | None]
    input_tokens: NotRequired[int]
    output_tokens: NotRequired[int]
    context_bytes: NotRequired[int]
    strategy: NotRequired[str]
    offset: NotRequired[int]
    failure_types: NotRequired[list[str]]
    estimated_cost_usd: NotRequired[float | None]


class ToolSelection(TypedDict):
    name: str
    args: dict


class InvestigationState(TypedDict):
    investigation_id: str
    tenant_id: str
    job_id: str
    reference_time: str
    model: str
    prompt_version: str
    graph_version: str
    validator_version: str
    model_config_version: str
    expires_at: float
    initial_index: int
    risks: list[dict]
    hypotheses: list[dict]
    commitments: list[dict]
    catalog: list[dict]
    evidence: list[dict]
    selections: list[ToolSelection]
    pending_tool: ToolSelection | None
    seen_calls: list[str]
    trace: list[TraceEvent]
    remaining_tools: int
    iterations: int
    model_calls: int
    repairs: int
    input_used: int
    output_used: int
    uncertain_input: int
    uncertain_output: int
    reserved_input: int
    reserved_output: int
    draft: dict | None
    findings: list[dict]
    contradictions: list[dict]
    missing_information: list[dict]
    recommendations: list[dict]
    validation_errors: list[str]
    health: str
    status: WorkflowStatus
    termination_reason: str
    next_node: str
    retry_node: str
    recoverable_count: int
    reinvestigated_snapshots: list[int]
    reinvestigating: bool
    no_progress_turns: int
