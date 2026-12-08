"""Persistent state transitions. All business scheduling is committed in PostgreSQL."""
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid5

from sqlalchemy import select

from backend.app.db.session import session
from backend.app.models.entities import (
    ExecutionEvent, RecoveryActionRun, RecoveryExecution, RecoveryPlanVersion, ScheduledWork, VerificationRun,
)
from backend.app.recovery.registry import RegistryError, get, locked_plan, refresh, require_planner, version_for
from backend.app.repositories.tenant import TenantRepository
from backend.app.schemas.recovery import RecoveryAction, RecoveryPlan

TERMINAL_ACTIONS = {"succeeded", "blocked", "failed", "cancelled", "skipped", "outcome_unknown"}
TERMINAL_EXECUTIONS = {"completed", "resolved", "unresolved", "blocked", "failed", "cancelled", "expired"}
WRITES = {"CREATE_INTERNAL_TASK", "CREATE_INTERNAL_NOTE", "PREPARE_EMAIL_DRAFT",
          "SEND_CLIENT_EMAIL", "SEND_CANDIDATE_EMAIL"}
INTERVENTIONS = WRITES - {"PREPARE_EMAIL_DRAFT"}


def now():
    return datetime.now(UTC)


def event(repo, execution, kind, **details):
    repo.add(ExecutionEvent, execution_id=execution.id, event=kind, details=details)


def transition(repo, execution, row, status, reason):
    if row.status == status and row.reason == reason:
        return
    before = row.status
    row.status, row.reason, row.updated_at = status, reason, now()
    event(repo, execution, "action_state" if isinstance(row, RecoveryActionRun) else "execution_state",
          record_id=str(row.id), previous=before, status=status, reason=reason)


def work(repo, kind, dedup, due, *, execution=None, action=None, data=None):
    existing = repo.find(ScheduledWork, ScheduledWork.deduplication_key == dedup)
    if existing:
        return existing
    return repo.add(
        ScheduledWork, execution_id=execution.id if execution else None, action_run_id=action.id if action else None,
        kind=kind, due_at=due, lease_until=None, lease_token=None, status="pending", dispatch_count=0,
        deduplication_key=dedup, data=data or {},
    )


def scoped(db, tenant):
    return TenantRepository(db, tenant)


def run_rows(repo, execution):
    return list(repo.db.scalars(select(RecoveryActionRun).where(
        RecoveryActionRun.tenant_id == repo.tenant_id, RecoveryActionRun.execution_id == execution.id,
    ).order_by(RecoveryActionRun.id)).all())


def lock_context(repo, execution_id):
    preliminary = get(repo, RecoveryExecution, execution_id)
    plan = locked_plan(repo, preliminary.plan_id)
    execution = repo.db.scalar(select(RecoveryExecution).where(
        RecoveryExecution.tenant_id == repo.tenant_id, RecoveryExecution.id == execution_id,
    ).with_for_update())
    return plan, execution


def begin(principal, plan_id, expected_version):
    require_planner(principal)
    with session() as db, db.begin():
        repo = scoped(db, principal.tenant_id)
        plan = locked_plan(repo, plan_id)
        version = version_for(repo, plan)
        if version.number != expected_version:
            raise RegistryError(409, "plan_version_superseded")
        if previous := repo.find(RecoveryExecution, RecoveryExecution.version_id == version.id):
            return describe(previous)
        refresh(repo, plan, version, now())
        if plan.status not in {"ready_for_execution", "awaiting_approval", "partially_approved"}:
            raise RegistryError(409, "plan_not_executable")
        document = RecoveryPlan.model_validate(version.document)
        if not document.actions:
            raise RegistryError(409, "plan_has_no_actions")
        parent = repo.find(RecoveryExecution, RecoveryExecution.followup["plan_id"].as_string() == str(plan_id))
        cycle = 2 if parent else 1
        execution = repo.add(
            RecoveryExecution, id=uuid5(version.id, "execution-v1"), plan_id=plan.id, job_id=plan.job_id,
            version_id=version.id, requested_by=principal.name, status="queued", reason="execution_requested",
            expires_at=min(version.expires_at, now() + timedelta(hours=12)), updated_at=now(), cycle=cycle, followup={},
        )
        for action in document.actions:
            run = repo.add(
                RecoveryActionRun, id=uuid5(execution.id, str(action.id)), execution_id=execution.id,
                action_id=action.id, version_id=version.id, payload_hash=action.payload_hash,
                status="queued", reason="execution_requested", updated_at=now(), attempts=0, intent={}, result={},
            )
            work(repo, "action", f"action:{run.id}:1", now(), execution=execution, action=run)
        event(repo, execution, "execution_requested", actor=principal.name, plan_id=str(plan.id),
              version=plan.version, investigation_id=str(plan.investigation_id), cycle=cycle)
        return describe(execution)


def describe(row):
    return {"id": row.id, "job_id": row.job_id, "plan_id": row.plan_id, "version_id": row.version_id,
            "status": row.status, "reason": row.reason, "updated_at": row.updated_at, "expires_at": row.expires_at,
            "cycle": row.cycle, "followup": row.followup}


def schedule_verification(repo, execution, action, document):
    for condition in document.verification:
        if condition.finding_id not in action.finding_ids:
            continue
        work(repo, "verify", f"verify:{execution.id}:{condition.finding_id}:1",
             min(condition.deadline, now() + timedelta(hours=condition.retry_interval_hours)),
             execution=execution, data={"finding_id": str(condition.finding_id), "attempt": 1})


def aggregate(repo, execution):
    if execution.status == "cancelled":
        return
    rows = run_rows(repo, execution)
    states = {row.status for row in rows}
    if any(state not in TERMINAL_ACTIONS for state in states):
        status = ("partially_completed" if "succeeded" in states else
                  "waiting_for_approval" if states <= {"awaiting_approval", "skipped", "blocked"} else
                  "waiting_for_dependency" if states <= {"waiting_for_dependency", "skipped", "blocked"} else
                  "running")
        transition(repo, execution, execution, status, "individual_actions_pending")
        return
    pending = repo.db.scalar(select(ScheduledWork.id).where(
        ScheduledWork.tenant_id == repo.tenant_id, ScheduledWork.execution_id == execution.id,
        ScheduledWork.kind == "verify", ScheduledWork.status != "done",
    ).limit(1))
    if pending:
        transition(repo, execution, execution, "waiting_for_verification", "intervention_receipts_recorded")
        return
    verification = list(repo.db.scalars(select(VerificationRun).where(
        VerificationRun.tenant_id == repo.tenant_id, VerificationRun.execution_id == execution.id,
    ).order_by(VerificationRun.attempt)).all())
    latest = {item.finding_id: item.outcome for item in verification}
    if latest:
        version = get(repo, RecoveryPlanVersion, execution.version_id)
        expected = {UUID(item["finding_id"]) for item in version.document["verification"]}
        if expected and expected <= latest.keys() and all(latest[key] == "resolved" for key in expected):
            transition(repo, execution, execution, "resolved", "fresh_operational_evidence")
        else:
            transition(repo, execution, execution, "unresolved", "verification_finished_without_resolution")
    elif states == {"succeeded"}:
        transition(repo, execution, execution, "completed", "actions_completed_without_resolution_claim")
    elif "succeeded" in states:
        transition(repo, execution, execution, "partially_completed", "some_actions_could_not_finish")
    elif all(row.reason == "action_expired" for row in rows):
        transition(repo, execution, execution, "expired", "action_execution_window_elapsed")
    elif "failed" in states or "outcome_unknown" in states:
        transition(repo, execution, execution, "failed", "action_failure_or_unknown")
    else:
        transition(repo, execution, execution, "blocked", "no_action_could_execute")


def cancel(principal, execution_id):
    require_planner(principal)
    with session() as db, db.begin():
        repo = scoped(db, principal.tenant_id)
        _, execution = lock_context(repo, execution_id)
        if execution.status in TERMINAL_EXECUTIONS:
            raise RegistryError(409, "execution_not_cancellable")
        transition(repo, execution, execution, "cancelled", "operator_cancelled_future_work")
        for run in run_rows(repo, execution):
            if run.status not in TERMINAL_ACTIONS and run.dispatched_at is None:
                transition(repo, execution, run, "cancelled", "cancelled_before_dispatch")
        return describe(execution)


def retry(principal, execution_id):
    require_planner(principal)
    with session() as db, db.begin():
        repo = scoped(db, principal.tenant_id)
        plan, execution = lock_context(repo, execution_id)
        if now() >= execution.expires_at or execution.status in TERMINAL_EXECUTIONS:
            raise RegistryError(409, "execution_retry_not_eligible")
        version = version_for(repo, plan)
        if execution.version_id != version.id:
            raise RegistryError(409, "execution_retry_not_eligible")
        rows = run_rows(repo, execution)
        eligible = [row for row in rows if row.status == "retry_scheduled" and row.attempts < 3]
        if not eligible:
            raise RegistryError(409, "no_retryable_action")
        for run in eligible:
            pending = repo.find(ScheduledWork, ScheduledWork.deduplication_key == f"action:{run.id}:{run.attempts+1}")
            if pending and pending.status == "pending":
                pending.due_at = now()
        event(repo, execution, "retry_requested", actor=principal.name, actions=len(eligible))
        return describe(execution)
