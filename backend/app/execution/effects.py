"""Typed, server-controlled operational preflight and effect mapping."""
import asyncio
from uuid import uuid4

from backend.app.agent.evidence import snapshot

from backend.app.core.identity import Principal, active_operator, execution_credential, investigation_reader
from backend.app.db.session import session
from backend.app.execution.store import WRITES, now
from backend.app.integrations.mcp_client import MCPClientError, SandboxMCPClient, server_urls
from backend.app.models.entities import Investigation
from backend.app.recovery.contracts import OUTCOMES, binding_for, dependency_justified
from backend.app.recovery.policy import EMAIL, EXTERNAL, canonical_hash, config, decide, duplicates, words
from backend.app.recovery.registry import get
from backend.app.recovery.workflow import PlanningWorkflow
from backend.app.repositories.tenant import TenantRepository
from backend.app.schemas.evidence import Evidence

MCP_WRITES = {
    "CREATE_INTERNAL_TASK": ("recruitment", "create_task"),
    "CREATE_INTERNAL_NOTE": ("recruitment", "create_note"),
    "PREPARE_EMAIL_DRAFT": ("communication", "create_draft"),
}
SYNTHETIC_SEND = {"SEND_CLIENT_EMAIL", "SEND_CANDIDATE_EMAIL"}


class PreflightError(ValueError):
    pass


async def preflight(tenant, actor, execution, document, action):
    if not active_operator(tenant, actor):
        raise PreflightError("requesting_actor_no_longer_authorized")
    if execution.job_id != document.job_id or document.tenant_id != tenant or binding_for(action) != action.payload_hash:
        raise PreflightError("scope_or_payload_mismatch")
    if now() >= min(action.due_at, execution.expires_at, document.expires_at):
        raise PreflightError("action_expired")
    for link in action.dependencies:
        predecessor = next((item for item in document.actions if item.id == link.action_id), None)
        if not predecessor or not dependency_justified(action.action_type, action.finding_ids,
                                                       action.intended_target_id, predecessor):
            raise PreflightError("unsupported_dependency")
    if action.action_type in MCP_WRITES:
        try:
            execution_credential(tenant)
        except LookupError:
            raise PreflightError("dedicated_executor_unavailable") from None
    with session() as db:
        original = get(TenantRepository(db, tenant), Investigation, document.investigation_id)
    principal = Principal(actor, tenant, frozenset({"read", "write"}))
    planner = PlanningWorkflow(principal, document.id, document.version, document.job_id, set())
    planner.investigation_updated_at = original.updated_at
    state = {"result": original.result, "evidence": original.evidence}
    try:
        async with asyncio.timeout(25):
            state.update(await planner.context(state))
    except TimeoutError:
        raise PreflightError("current_sources_unavailable") from None
    current = state["current"]
    if not current or not current["current"]:
        raise PreflightError("current_job_or_sources_changed")
    state.update(planner.eligibility(state))
    finding = next((item for item in state["eligibility"] if item.finding_id == action.finding_ids[0]), None)
    if finding is None:
        raise PreflightError("finding_no_longer_eligible")
    if action.action_type == "REQUEST_HUMAN_REVIEW" and finding.outcome not in {"requires_human_review", "actionable"}:
        raise PreflightError("review_has_no_material_concern")
    if action.action_type in WRITES and finding.outcome != "actionable":
        raise PreflightError("finding_no_longer_eligible")
    owner = current["recruiter_id"]
    target_valid = str(action.responsible_actor_id) == owner and str(action.intended_target_id) == owner
    args = {"job_id": str(execution.job_id), "idempotency_key": str(action.idempotency_key)}
    payload = action.payload
    duplicate = duplicates(action.action_type, getattr(payload, "title", None), current["tasks"], "", set())
    duplicate_reason = duplicate
    if action.action_type == "CREATE_INTERNAL_TASK" and payload.kind == "task":
        target_valid &= str(payload.assignee_id) == owner
        args.update(assignee_id=str(payload.assignee_id), title=payload.title, due_at=action.due_at.isoformat())
    elif action.action_type == "CREATE_INTERNAL_NOTE" and payload.kind == "note":
        topic = OUTCOMES[finding.category][2]
        target_valid &= payload.body == f"Recovery planning identified an operational issue concerning {topic}. See linked evidence."
        reader = SandboxMCPClient(server_urls(), investigation_reader(tenant))
        records = await reader.call("recruitment", "get_activities", {"job_id": str(execution.job_id), "limit": 50})
        if records.status != "ok" or records.next_offset is not None:
            raise PreflightError("note_duplicate_check_incomplete")
        if any(row.content.get("body") == payload.body for row in records.records):
            duplicate_reason = "duplicate_note_exists"
        args.update(body=payload.body)
    elif action.action_type in EXTERNAL and payload.kind == "email":
        selected = current["recipients"].get(str(action.intended_target_id))
        target_valid = (str(action.responsible_actor_id) == owner and action.intended_target_id == payload.recipient_record_id
                        and selected == {"email": payload.recipient, "audience": payload.audience}
                        and bool(EMAIL.fullmatch(payload.recipient)))
        if payload.audience == "candidate":
            exact = {(cite.evidence_id, cite.snapshot_hash) for cite in finding.evidence}
            target_valid &= any(item["intended_recipient"] == payload.recipient and {
                (ref["evidence_id"], ref["snapshot_hash"]) for ref in item["source_evidence"]
            } <= exact for item in current["candidate_commitments"])
        topic = OUTCOMES[finding.category][2]
        question = "Could you share an update on the next step?" if payload.audience == "candidate" else (
            f"Could you share the current status of {topic}, and let us know who can confirm the next step?"
        )
        target_valid &= payload.subject == "Recruitment follow-up" and payload.body == f"Hello,\n\n{question}\n\nThank you."
        matches = {item["content"]["thread_id"] for item in current["messages"]
                   if payload.recipient in {item["content"].get("sender"), item["content"].get("recipient")}}
        original_history = {row.snapshot_hash for row in document.current_observations
                            if row.evidence.source_system == "communication"
                            and payload.recipient in {row.evidence.content.get("sender"),
                                                      row.evidence.content.get("recipient")}}
        current_history = {snapshot(Evidence.model_validate(item), now(), "search_emails", uuid4()).snapshot_hash
                           for item in current["messages"]
                           if payload.recipient in {item["content"].get("sender"), item["content"].get("recipient")}}
        if original_history != current_history:
            raise PreflightError("recipient_thread_history_changed")
        if len(matches) != 1:
            raise PreflightError("cannot_verify_unique_recipient_thread")
        if any(item["content"].get("recipient") == payload.recipient
               and item["content"].get("state") == "historical_outbound"
               and words(item["content"].get("body", "")) == words(payload.body) for item in current["messages"]):
            duplicate_reason = "equivalent_communication_already_exists"
        thread_id = matches.pop()
        if action.action_type == "PREPARE_EMAIL_DRAFT":
            reader = SandboxMCPClient(server_urls(), investigation_reader(tenant))
            thread = await reader.call("communication", "get_email_thread", {"thread_id": thread_id, "limit": 30})
            if thread.status != "ok" or thread.next_offset is not None:
                raise PreflightError("draft_duplicate_check_incomplete")
            if any(item.content.get("state") == "draft" and item.content.get("recipient") == payload.recipient
                   and item.content.get("body") == payload.body for item in thread.records):
                duplicate_reason = "equivalent_draft_already_exists"
        args = {"thread_id": thread_id, "recipient": payload.recipient, "body": payload.body,
                "idempotency_key": str(action.idempotency_key)}
    elif action.action_type == "SCHEDULE_VERIFICATION" and payload.kind == "verification":
        target_valid &= (finding.outcome == "actionable" and payload.condition in document.verification and payload.condition.deadline > now()
                         and payload.condition.finding_id in action.finding_ids)
        args = {}
    elif action.action_type == "REQUEST_HUMAN_REVIEW" and payload.kind == "review":
        args = {}
    else:
        raise PreflightError("unsupported_action_contract")

    policy = decide(settings=config(), tenant=str(tenant), company=current["company_id"],
                    action_type=action.action_type, actor_can_plan=True, eligibility=finding,
                    current=current["current"], target_valid=target_valid, duplicate=duplicate_reason,
                    due_at=action.due_at, now=now())
    if (policy.policy_version != action.policy.policy_version or policy.outcome not in {"allowed", "approval_required"}
            or (policy.outcome == "approval_required") != action.approval.required):
        raise PreflightError(duplicate_reason or "current_policy_target_or_scope_denied")
    source, operation = MCP_WRITES.get(action.action_type, (None, action.action_type))
    return {"operation": operation, "server": source, "arguments": args,
            "immutable_payload": action.payload.model_dump(mode="json"), "canonical_hash": action.payload_hash,
            "args_hash": canonical_hash(args), "key": str(action.idempotency_key),
            "policy_version": policy.policy_version}


def run_remote(tenant, intent):
    return asyncio.run(SandboxMCPClient(server_urls(), execution_credential(tenant)).call(
        intent["server"], intent["operation"], intent["arguments"],
    ))
