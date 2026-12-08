"""Worker protocol: claim, preflight, authorize intent, dispatch, then reconcile."""
import asyncio
import os
from datetime import timedelta

from sqlalchemy import func, select

from backend.app.core.identity import active_operator
from backend.app.db.session import session
from backend.app.execution import effects, outbox, store
from backend.app.integrations.mcp_client import MCPClientError
from backend.app.models.entities import (
    ApprovalConsumption, AuditEvent, RecoveryActionRun, RecoveryApproval, RecoveryPlanVersion, SyntheticDelivery,
)
from backend.app.recovery.contracts import binding_for
from backend.app.recovery.policy import canonical_hash, config
from backend.app.recovery.registry import binding_matches, get, job_still_current, recipient_still_valid, refresh, version_for
from backend.app.schemas.recovery import RecoveryPlan

MAX_ATTEMPTS = 3
TRANSIENT = {"timeout", "connection_or_protocol_failure", "invalid_response"}


def receipt(repo, action, intent):
    if not intent or not intent.get("server"):
        return None
    return repo.find(AuditEvent, AuditEvent.actor == "execution-worker", AuditEvent.operation == intent["operation"],
                     AuditEvent.idempotency_key == str(action.idempotency_key), AuditEvent.outcome == "succeeded")


def load(db, tenant, work_id, token):
    row = outbox.fetch_claim(db, tenant, work_id, token, "running")
    if not row:
        return None
    repo = store.scoped(db, tenant)
    plan, execution = store.lock_context(repo, row.execution_id)
    run = get(repo, RecoveryActionRun, row.action_run_id)
    version = get(repo, RecoveryPlanVersion, execution.version_id)
    document = RecoveryPlan.model_validate(version.document)
    action = next(item for item in document.actions if item.id == run.action_id)
    return repo, row, plan, execution, run, version, document, action


def complete(repo, row, execution, run, document, action, result):
    run.result = result
    run.completed_at = store.now()
    store.transition(repo, execution, run, "succeeded", "effect_receipt_confirmed")
    row.status = "done"
    store.event(repo, execution, "action_receipt", action_id=str(action.id), **result)
    if execution.status != "cancelled" and action.action_type not in {"REQUEST_HUMAN_REVIEW", "PREPARE_EMAIL_DRAFT"}:
        store.schedule_verification(repo, execution, action, document)
    store.aggregate(repo, execution)


def stopped(repo, row, execution, run, status, reason):
    store.transition(repo, execution, run, status, reason)
    row.status = "done"
    store.event(repo, execution, "preflight_or_effect_blocked", reason=reason, action_id=str(run.action_id))
    store.aggregate(repo, execution)


def record_receipt(row):
    records = row.details.get("response", {}).get("records", [])
    return {"operation": row.operation, "response_status": "ok", "record_ids": [item["record_id"] for item in records],
            "mcp_audit_id": str(row.id)}


def prepare(tenant, work_id, token):
    with session() as db, db.begin():
        context = load(db, tenant, work_id, token)
        if not context:
            return None
        repo, row, plan, execution, run, version, document, action = context
        if run.status in store.TERMINAL_ACTIONS:
            row.status = "done"
            return None
        # Reconcile a committed MCP effect before deciding whether a new call is permitted.
        if existing := receipt(repo, action, run.intent):
            complete(repo, row, execution, run, document, action, record_receipt(existing))
            return None
        if execution.status == "cancelled":
            stopped(repo, row, execution, run, "outcome_unknown" if run.dispatched_at else "cancelled",
                    "cancelled_after_dispatch" if run.dispatched_at else "cancelled_before_dispatch")
            return None
        if version_for(repo, plan).id != version.id:
            stopped(repo, row, execution, run, "outcome_unknown" if run.dispatched_at else "blocked", "plan_version_superseded")
            return None
        timestamp = store.now()
        if timestamp >= min(action.due_at, execution.expires_at):
            stopped(repo, row, execution, run, "outcome_unknown" if run.dispatched_at else "blocked", "action_expired")
            return None
        refresh(repo, plan, version, timestamp)
        if plan.status not in {"ready_for_execution", "awaiting_approval", "partially_approved"}:
            stopped(repo, row, execution, run, "outcome_unknown" if run.dispatched_at else "blocked", "plan_inactive")
            return None
        runs = {item.action_id: item for item in store.run_rows(repo, execution)}
        prerequisites = [runs[item.action_id].status for item in action.dependencies]
        if any(status in store.TERMINAL_ACTIONS - {"succeeded"} for status in prerequisites):
            stopped(repo, row, execution, run, "skipped", "dependency_did_not_succeed")
            return None
        if any(status != "succeeded" for status in prerequisites):
            store.transition(repo, execution, run, "waiting_for_dependency", "dependency_pending")
            outbox.reschedule(row, timestamp + timedelta(seconds=3))
            store.aggregate(repo, execution)
            return None
        if action.approval.required:
            approval = repo.find(RecoveryApproval, RecoveryApproval.action_id == action.id,
                                 RecoveryApproval.version_id == version.id)
            if approval is None or approval.status not in {"approved", "consumed"}:
                if run.intent or (approval and approval.status in {"revoked", "superseded", "expired", "rejected"}):
                    stopped(repo, row, execution, run, "blocked", "approval_inactive")
                    return None
                store.transition(repo, execution, run, "awaiting_approval", "human_approval_pending")
                outbox.reschedule(row, timestamp + timedelta(seconds=3))
                store.aggregate(repo, execution)
                return None
        store.transition(repo, execution, run, "preflight_running", "fresh_mcp_preflight")
        store.aggregate(repo, execution)
        db.flush()
        db.expunge(execution)
        return execution, document, action, execution.requested_by


def active_binding(repo, plan, execution, run, version, document, action):
    timestamp = store.now()
    policy = config()
    policy_version = f"{policy.version}:{canonical_hash(policy.model_dump(mode='json'))[:16]}"
    if (execution.status == "cancelled" or plan.version != document.version
            or plan.status not in {"ready_for_execution", "awaiting_approval", "partially_approved"}
            or timestamp >= min(action.due_at, execution.expires_at, version.expires_at)
            or not active_operator(repo.tenant_id, execution.requested_by)
            or action.policy.policy_version != policy_version or action.payload_hash != run.payload_hash
            or binding_for(action) != run.payload_hash or not job_still_current(repo, plan, version)
            or not recipient_still_valid(repo, action, version)):
        return False
    return True


def authorize_intent(tenant, work_id, token, intent):
    with session() as db, db.begin():
        context = load(db, tenant, work_id, token)
        if not context:
            return False
        repo, row, plan, execution, run, version, document, action = context
        if not active_binding(repo, plan, execution, run, version, document, action):
            stopped(repo, row, execution, run, "outcome_unknown" if run.dispatched_at else "blocked",
                    "context_or_authority_changed_before_intent")
            return False
        if run.intent and run.intent != intent:
            stopped(repo, row, execution, run, "outcome_unknown" if run.dispatched_at else "blocked", "intent_payload_changed")
            return False
        if action.approval.required:
            approval = repo.find(RecoveryApproval, RecoveryApproval.action_id == action.id,
                                 RecoveryApproval.version_id == version.id)
            if (not approval or not binding_matches(action, approval)
                    or (store.now() >= approval.expires_at and not run.dispatched_at)):
                stopped(repo, row, execution, run, "blocked", "approval_binding_invalid")
                return False
            if not run.intent:
                if approval.status != "approved":
                    stopped(repo, row, execution, run, "blocked", "approval_not_current")
                    return False
                binding = repo.add(
                    ApprovalConsumption, approval_id=approval.id, action_run_id=run.id,
                    binding={"plan_version": document.version, "action_id": str(action.id),
                             "type": action.action_type, "payload_hash": action.payload_hash,
                             "recipient": approval.intended_recipient, "dispatch_work_id": str(row.id)},
                )
                approval.status = "consumed"
                store.event(repo, execution, "approval_consumed", approval_id=str(approval.id),
                            consumption_id=str(binding.id), action_id=str(action.id))
            elif approval.status != "consumed" or not repo.find(
                ApprovalConsumption, ApprovalConsumption.approval_id == approval.id,
                ApprovalConsumption.action_run_id == run.id,
            ):
                stopped(repo, row, execution, run, "blocked", "approval_revoked_or_consumption_missing")
                return False
        run.intent = intent
        store.event(repo, execution, "intent_authorized", action_id=str(action.id), operation=intent["operation"],
                    payload_hash=action.payload_hash, idempotency_key=intent["key"], work_id=str(row.id))
        return True


def dispatch_marker(tenant, work_id, token):
    with session() as db, db.begin():
        context = load(db, tenant, work_id, token)
        if not context:
            return False
        repo, row, plan, execution, run, version, document, action = context
        if not active_binding(repo, plan, execution, run, version, document, action):
            stopped(repo, row, execution, run, "outcome_unknown" if run.dispatched_at else "blocked",
                    "context_changed_before_dispatch")
            return False
        if action.approval.required:
            approval = repo.find(RecoveryApproval, RecoveryApproval.action_id == action.id,
                                 RecoveryApproval.version_id == version.id)
            if (not approval or approval.status != "consumed" or not binding_matches(action, approval)
                    or (run.dispatched_at is None and store.now() >= approval.expires_at)):
                stopped(repo, row, execution, run, "blocked", "approval_not_current_at_dispatch")
                return False
        if run.attempts >= MAX_ATTEMPTS:
            stopped(repo, row, execution, run, "outcome_unknown", "attempt_limit_reached_without_receipt")
            return False
        run.attempts += 1
        run.dispatched_at = run.dispatched_at or store.now()
        store.transition(repo, execution, run, "executing", "dispatch_committed")
        store.event(repo, execution, "attempt_started", action_id=str(action.id), attempt=run.attempts,
                    operation=run.intent["operation"], work_id=str(row.id), celery_task_id=str(token))
        return True


def retry_transient(repo, row, execution, run, reason):
    row.status = "done"
    if run.attempts >= MAX_ATTEMPTS:
        stopped(repo, row, execution, run, "outcome_unknown", "unconfirmed_effect_after_bounded_retries")
        return
    jitter = run.id.int % 1000 / 1000
    due = store.now() + timedelta(seconds=2 ** run.attempts + jitter)
    store.transition(repo, execution, run, "retry_scheduled", reason)
    store.work(repo, "action", f"action:{run.id}:{run.attempts+1}", due, execution=execution, action=run)
    store.event(repo, execution, "retry_scheduled", action_id=str(run.action_id), reason=reason, due_at=due.isoformat())
    store.aggregate(repo, execution)


def send_effect(tenant, work_id, token):
    with session() as db, db.begin():
        context = load(db, tenant, work_id, token)
        if not context:
            return
        repo, row, plan, execution, run, version, document, action = context
        if existing := receipt(repo, action, run.intent):
            complete(repo, row, execution, run, document, action, record_receipt(existing))
            return
        if not active_binding(repo, plan, execution, run, version, document, action):
            stopped(repo, row, execution, run, "outcome_unknown", "dispatch_intent_exists_but_context_changed")
            return
        if effects.canonical_hash(run.intent["arguments"]) != run.intent["args_hash"]:
            stopped(repo, row, execution, run, "blocked", "immutable_arguments_hash_mismatch")
            return
        if action.action_type in store.WRITES:
            db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(
                f"execution-write:{tenant}:{execution.job_id}", 0,
            ))))
            try:
                fresh = asyncio.run(effects.preflight(tenant, execution.requested_by, execution, document, action))
            except (effects.PreflightError, MCPClientError) as error:
                reason = str(error) if isinstance(error, effects.PreflightError) else "pre_dispatch_mcp_unavailable"
                stopped(repo, row, execution, run, "outcome_unknown" if run.attempts > 1 else "blocked", reason)
                return
            if fresh != run.intent:
                stopped(repo, row, execution, run, "outcome_unknown" if run.attempts > 1 else "blocked",
                        "live_intent_changed_before_effect")
                return
        if action.action_type in effects.SYNTHETIC_SEND:
            delivery = repo.find(SyntheticDelivery, SyntheticDelivery.deduplication_key == action.fingerprint)
            if delivery and delivery.action_run_id != run.id:
                stopped(repo, row, execution, run, "blocked", "equivalent_synthetic_delivery_exists")
                return
            delivery = delivery or repo.add(
                SyntheticDelivery, execution_id=execution.id, action_run_id=run.id, payload_hash=action.payload_hash,
                payload=run.intent["immutable_payload"], deduplication_key=action.fingerprint,
            )
            complete(repo, row, execution, run, document, action, {
                "operation": "SIMULATED_DELIVERY", "response_status": "simulated_only", "receipt_id": str(delivery.id),
            })
            return
        if not run.intent["server"]:
            if action.action_type == "REQUEST_HUMAN_REVIEW":
                store.event(repo, execution, "human_review_requested", action_id=str(action.id))
            complete(repo, row, execution, run, document, action, {
                "operation": action.action_type, "response_status": "recorded_in_execution",
            })
            return
        # Hold the work and plan locks during the bounded call. The MCP service commits its own idempotent receipt.
        fault = row.data.get("fault") if os.getenv("UNSTALL_TEST_FAULTS") == "1" else None
        try:
            if fault == "timeout_before_mcp":
                raise MCPClientError(run.intent["server"], run.intent["operation"], "timeout")
            response = effects.run_remote(tenant, run.intent)
            if fault == "timeout_after_mcp_success" and response.status == "ok":
                raise MCPClientError(run.intent["server"], run.intent["operation"], "timeout")
        except MCPClientError as error:
            if existing := receipt(repo, action, run.intent):
                complete(repo, row, execution, run, document, action, record_receipt(existing))
            elif error.reason in TRANSIENT:
                retry_transient(repo, row, execution, run, error.reason)
            else:
                stopped(repo, row, execution, run, "failed", "permanent_mcp_error")
            return
        if response.status != "ok":
            stopped(repo, row, execution, run, "blocked", f"mcp_{response.status}")
            return
        if fault == "exit_after_mcp_success":
            # Actual prefork child exits after the remote commit, before the local receipt.
            os._exit(73)
        complete(repo, row, execution, run, document, action, {
            "operation": run.intent["operation"], "response_status": "ok",
            "record_ids": [str(item.record_id) for item in response.records],
        })


def action_work(tenant, work_id, token):
    prepared = prepare(tenant, work_id, token)
    if prepared is None:
        return
    execution, document, action, actor = prepared
    try:
        intent = asyncio.run(effects.preflight(tenant, actor, execution, document, action))
    except (effects.PreflightError, MCPClientError) as error:
        with session() as db, db.begin():
            context = load(db, tenant, work_id, token)
            if context:
                repo, row, _, execution, run, _, _, _ = context
                stopped(repo, row, execution, run, "outcome_unknown" if run.dispatched_at else "blocked",
                        str(error) if isinstance(error, effects.PreflightError) else "preflight_mcp_unavailable")
        return
    if authorize_intent(tenant, work_id, token, intent) and dispatch_marker(tenant, work_id, token):
        send_effect(tenant, work_id, token)
