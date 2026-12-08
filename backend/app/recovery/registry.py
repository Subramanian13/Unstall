"""Tenant-scoped storage and transactional recovery lifecycle."""
from datetime import UTC, datetime
from uuid import UUID, uuid5

from sqlalchemy import func, select

from backend.app.core.identity import Principal
from backend.app.db.session import session
from backend.app.models.entities import (
    ApprovalConsumption, Candidate, ClientContact, Investigation, Job, RecoveryActionRow, RecoveryActionRun,
    RecoveryApproval, RecoveryAuditEvent,
    RecoveryPlanRow, RecoveryPlanVersion,
)
from backend.app.recovery.contracts import binding_for
from backend.app.recovery.policy import canonical_hash, config
from backend.app.repositories.tenant import TenantRepository
from backend.app.schemas.recovery import ApprovalResult, EmailPayload, RecoveryAction, RecoveryPlan

TERMINAL = {"rejected", "expired", "superseded", "cancelled"}
OPEN_PLANS = {"awaiting_approval", "partially_approved", "ready_for_execution"}
REVISABLE = OPEN_PLANS | {"draft", "validation_failed", "rejected", "expired"}


class RegistryError(ValueError):
    def __init__(self, code, detail):
        self.code = code
        self.detail = detail
        super().__init__(detail)


def get(repo, model, identity):
    row = repo.get(model, identity)
    if row is None:
        raise RegistryError(404, "resource_not_found")
    return row


def fetch_investigation(principal, investigation_id):
    with session() as db:
        return get(TenantRepository(db, principal.tenant_id), Investigation, investigation_id)


def plan_id_for(investigation_id):
    return uuid5(investigation_id, "recovery-plan-v1")


def version_for(repo, plan, number=None):
    row = repo.find(RecoveryPlanVersion, RecoveryPlanVersion.plan_id == plan.id,
                    RecoveryPlanVersion.number == (number or plan.version))
    if row is None:
        raise RegistryError(404, "plan_version_not_found")
    return row


def locked_plan(repo, plan_id):
    row = repo.db.scalar(select(RecoveryPlanRow).where(
        RecoveryPlanRow.tenant_id == repo.tenant_id, RecoveryPlanRow.id == plan_id,
    ).with_for_update())
    if row is None:
        raise RegistryError(404, "resource_not_found")
    return row


def audit(repo, plan, actor, event, details):
    repo.add(RecoveryAuditEvent, plan_id=plan.id, version=plan.version, actor=actor, event=event, details=details)


def approvals_for(repo, version_id):
    return list(repo.db.scalars(select(RecoveryApproval).where(
        RecoveryApproval.tenant_id == repo.tenant_id, RecoveryApproval.version_id == version_id,
    ).order_by(RecoveryApproval.id)).all())


def fingerprints(repo, job_id, exclude, now):
    return set(repo.db.scalars(
        select(RecoveryActionRow.fingerprint).join(
            RecoveryPlanVersion,
            (RecoveryPlanVersion.id == RecoveryActionRow.version_id)
            & (RecoveryPlanVersion.tenant_id == RecoveryActionRow.tenant_id),
        ).join(
            RecoveryPlanRow,
            (RecoveryPlanRow.id == RecoveryPlanVersion.plan_id)
            & (RecoveryPlanRow.tenant_id == RecoveryPlanVersion.tenant_id),
        ).where(
            RecoveryPlanRow.tenant_id == repo.tenant_id, RecoveryPlanRow.job_id == job_id,
            RecoveryPlanRow.id != exclude, RecoveryPlanRow.version == RecoveryPlanVersion.number,
            RecoveryPlanVersion.expires_at > now, RecoveryPlanRow.status.in_(OPEN_PLANS),
        )
    ).all())


def active_fingerprints(principal, job_id, exclude):
    with session() as db:
        return fingerprints(TenantRepository(db, principal.tenant_id), job_id, exclude, datetime.now(UTC))


def require_planner(principal):
    if not {"read", "write"} <= principal.scopes:
        raise RegistryError(403, "recovery_planning_scope_required")


def create_version(principal: Principal, plan_data: RecoveryPlan, expected_version: int | None):
    require_planner(principal)
    if plan_data.tenant_id != principal.tenant_id:
        raise RegistryError(404, "resource_not_found")
    with session() as db, db.begin():
        repo = TenantRepository(db, principal.tenant_id)
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(
            f"recovery:{principal.tenant_id}:{plan_data.job_id}", 0,
        ))))
        now = datetime.now(UTC)
        source = get(repo, Investigation, plan_data.investigation_id)
        if source.job_id != plan_data.job_id:
            raise RegistryError(409, "investigation_job_mismatch")
        if expected_version is None:
            if repo.get(RecoveryPlanRow, plan_data.id):
                raise RegistryError(409, "recovery_plan_already_exists")
            plan = repo.add(RecoveryPlanRow, id=plan_data.id, investigation_id=plan_data.investigation_id,
                            job_id=plan_data.job_id, status="draft", version=1, requesting_actor=principal.name)
        else:
            plan = locked_plan(repo, plan_data.id)
            if plan.version != expected_version or plan.status not in REVISABLE:
                raise RegistryError(409, "plan_version_or_state_conflict")
            previous = version_for(repo, plan)
            for approval in approvals_for(repo, previous.id):
                if approval.status in {"pending", "approved", "revoked"}:
                    approval.status = "superseded"
                    audit(repo, plan, principal.name, "approval_superseded", {"approval_id": str(approval.id)})
            audit(repo, plan, principal.name, "version_superseded", {"version_id": str(previous.id)})
            plan.version += 1
        if plan.version != plan_data.version:
            raise RegistryError(409, "plan_version_or_state_conflict")
        collisions = fingerprints(repo, plan.job_id, plan.id, now) & {action.fingerprint for action in plan_data.actions}
        if collisions:
            # The transaction-level recheck prevents two simultaneous planners from publishing the same intervention.
            plan_data = plan_data.model_copy(update={
                "status": "validation_failed", "actions": [], "verification": [],
                "trace": [*plan_data.trace, {"event": "duplicate_detected_at_publish", "count": len(collisions)}],
            })
        if plan_data.expires_at <= now:
            plan_data = plan_data.model_copy(update={"status": "expired", "actions": [], "verification": []})
        plan.status = plan_data.status
        version = repo.add(RecoveryPlanVersion, id=plan_data.version_id, plan_id=plan.id, number=plan.version,
                           expires_at=plan_data.expires_at, document=plan_data.model_dump(mode="json"))
        for action in plan_data.actions:
            repo.add(RecoveryActionRow, id=action.id, version_id=version.id, payload_hash=action.payload_hash,
                     fingerprint=action.fingerprint, document=action.model_dump(mode="json"))
            if action.approval.required:
                approval = repo.add(
                    RecoveryApproval, id=uuid5(action.id, "approval-v1"), plan_id=plan.id, version_id=version.id,
                    action_id=action.id, payload_hash=action.payload_hash, action_type=action.action_type,
                    intended_recipient=action.payload.recipient if isinstance(action.payload, EmailPayload) else None,
                    requesting_actor=principal.name, expires_at=min(action.due_at, version.expires_at), status="pending",
                )
                audit(repo, plan, principal.name, "approval_requested",
                      {"approval_id": str(approval.id), "action_id": str(action.id), "payload_hash": action.payload_hash})
        audit(repo, plan, principal.name, "plan_created" if expected_version is None else "plan_revised",
              {"status": plan.status, "version_id": str(version.id)})
        return plan_data


def refresh(repo, plan, version, now):
    if plan.status in TERMINAL or plan.status == "validation_failed":
        return
    approvals = approvals_for(repo, version.id)
    for approval in approvals:
        if approval.status in {"pending", "approved", "revoked"} and now >= approval.expires_at:
            approval.status = "expired"
            audit(repo, plan, "system", "approval_expired", {"approval_id": str(approval.id)})
    if now >= version.expires_at or any(approval.status == "expired" for approval in approvals):
        plan.status = "expired"
        audit(repo, plan, "system", "plan_expired", {})
        return
    current_policy = config()
    policy_version = f"{current_policy.version}:{canonical_hash(current_policy.model_dump(mode='json'))[:16]}"
    if any(item["policy"]["policy_version"] != policy_version for item in version.document.get("actions", [])):
        plan.status = "validation_failed"
        for approval in approvals:
            if approval.status in {"pending", "approved"}:
                approval.status = "revoked"
                audit(repo, plan, "system", "approval_revoked_on_policy_change", {"approval_id": str(approval.id)})
        audit(repo, plan, "system", "structured_policy_changed", {})
        return
    if approvals:
        statuses = {approval.status for approval in approvals}
        independent = any(not entry["approval"]["required"] and entry["action_type"] != "SCHEDULE_VERIFICATION"
                          for entry in version.document.get("actions", []))
        if "rejected" in statuses and not (statuses & {"pending", "approved", "consumed"} or independent):
            plan.status = "rejected"
        elif statuses <= {"approved", "consumed"}:
            plan.status = "ready_for_execution"
        elif statuses & {"approved", "consumed"} or ("rejected" in statuses and independent):
            plan.status = "partially_approved"
        else:
            plan.status = "awaiting_approval"


def fetch_plan(principal, plan_id, number=None):
    with session() as db, db.begin():
        repo = TenantRepository(db, principal.tenant_id)
        plan = locked_plan(repo, plan_id)
        version = version_for(repo, plan, number)
        if version.number == plan.version:
            refresh(repo, plan, version, datetime.now(UTC))
        status = plan.status if version.number == plan.version else "superseded"
        return RecoveryPlan.model_validate({**version.document, "status": status})


def list_plans(principal, limit, offset):
    with session() as db, db.begin():
        repo = TenantRepository(db, principal.tenant_id)
        rows, cursor = repo.page(RecoveryPlanRow, limit=limit, offset=offset)
        items = []
        for row in rows:
            row = locked_plan(repo, row.id)
            version = version_for(repo, row)
            refresh(repo, row, version, datetime.now(UTC))
            document = RecoveryPlan.model_validate(version.document)
            items.append({"id": row.id, "job_id": row.job_id, "investigation_id": row.investigation_id,
                          "version": row.version, "status": row.status, "created_at": row.created_at,
                          "objective": document.objective.description, "priority": document.priority,
                          "action_count": len(document.actions),
                          "approval_count": sum(action.approval.required for action in document.actions)})
        return {"records": items, "next_offset": cursor}


def trace(principal, plan_id):
    with session() as db:
        repo = TenantRepository(db, principal.tenant_id)
        plan = get(repo, RecoveryPlanRow, plan_id)
        version = version_for(repo, plan)
        events, _ = repo.page(RecoveryAuditEvent, RecoveryAuditEvent.plan_id == plan_id, limit=50, offset=0,
                              order=(RecoveryAuditEvent.created_at.desc(),))
        return {
            "plan_id": plan.id, "investigation_id": plan.investigation_id, "version": plan.version,
            "model": version.document.get("model"), "prompt_version": version.document["prompt_version"],
            "planning": version.document["trace"],
            "audit": [{"event": event.event, "actor": event.actor, "details": event.details, "version": event.version,
                       "timestamp": event.created_at} for event in events],
        }


def cancel(principal, plan_id):
    require_planner(principal)
    with session() as db, db.begin():
        repo = TenantRepository(db, principal.tenant_id)
        plan = locked_plan(repo, plan_id)
        version = version_for(repo, plan)
        refresh(repo, plan, version, datetime.now(UTC))
        if plan.status not in OPEN_PLANS | {"draft", "validation_failed"}:
            raise RegistryError(409, "plan_cannot_be_cancelled")
        for item in approvals_for(repo, version.id):
            if item.status in {"pending", "approved"}:
                item.status = "revoked"
                audit(repo, plan, principal.name, "approval_revoked_on_cancel", {"approval_id": str(item.id)})
        plan.status = "cancelled"
        audit(repo, plan, principal.name, "plan_cancelled", {})
        return {"id": plan.id, "status": plan.status}


def public_approval(row, version):
    return ApprovalResult(
        id=row.id, plan_id=row.plan_id, version_id=row.version_id, plan_version=version.number,
        action_id=row.action_id, action_type=row.action_type, payload_hash=row.payload_hash,
        intended_recipient=row.intended_recipient, requesting_actor=row.requesting_actor,
        deciding_actor=row.deciding_actor, decided_at=row.decided_at, expires_at=row.expires_at, status=row.status,
    )


def list_approvals(principal, limit, offset):
    with session() as db, db.begin():
        repo = TenantRepository(db, principal.tenant_id)
        rows, cursor = repo.page(RecoveryApproval, limit=limit, offset=offset)
        for plan_id in sorted({row.plan_id for row in rows}):
            plan = locked_plan(repo, plan_id)
            refresh(repo, plan, version_for(repo, plan), datetime.now(UTC))
        return {"records": [public_approval(row, get(repo, RecoveryPlanVersion, row.version_id)) for row in rows],
                "next_offset": cursor}


def binding_matches(action, approval):
    recipient = action.payload.recipient if isinstance(action.payload, EmailPayload) else None
    return (approval.action_id == action.id and approval.action_type == action.action_type
            and approval.intended_recipient == recipient and approval.payload_hash == action.payload_hash
            and binding_for(action) == action.payload_hash)


def recipient_still_valid(repo, action, version):
    if not isinstance(action.payload, EmailPayload):
        return True
    is_client = action.payload.audience == "client"
    model = ClientContact if is_client else Candidate
    row = repo.get(model, action.payload.recipient_record_id)
    if row is None or row.email != action.payload.recipient:
        return False
    observations = version.document.get("current_observations", [])
    if is_client:
        return any(item["evidence"]["evidence_id"].startswith("recruitment:jobs:")
                   and item["evidence"]["content"].get("company_id") == str(row.company_id) for item in observations)
    return any(item["evidence"]["evidence_id"].startswith("recruitment:applications:")
               and item["evidence"]["content"].get("candidate_id") == str(row.id) for item in observations)


def job_still_current(repo, plan, version):
    job = repo.get(Job, plan.job_id)
    return bool(job and job.status == "open" and any(
        item["evidence"]["evidence_id"] == f"recruitment:jobs:{job.id}"
        and datetime.fromisoformat(item["evidence"]["timestamp"]) == job.updated_at
        for item in version.document.get("current_observations", [])
    ))


def decide_approval(principal, approval_id, operation, expected_hash):
    if not {"approve", "read"} <= principal.scopes:
        raise RegistryError(403, "approval_scope_required")
    error = None
    with session() as db, db.begin():
        repo = TenantRepository(db, principal.tenant_id)
        approval = get(repo, RecoveryApproval, approval_id)
        plan = locked_plan(repo, approval.plan_id)
        # Acquiring the parent row first serializes decisions, revisions and expiration.
        db.refresh(approval, with_for_update=True)
        version = version_for(repo, plan)
        now = datetime.now(UTC)
        refresh(repo, plan, version, now)
        if approval.version_id != version.id or plan.status not in OPEN_PLANS or now >= approval.expires_at:
            error = RegistryError(409, "approval_inactive_or_expired")
        elif approval.requesting_actor == principal.name:
            error = RegistryError(403, "self_approval_forbidden")
        elif approval.payload_hash != expected_hash:
            error = RegistryError(409, "approval_payload_mismatch")
        else:
            action_row = get(repo, RecoveryActionRow, approval.action_id)
            action = RecoveryAction.model_validate(action_row.document)
            policy = config()
            policy_version = f"{policy.version}:{canonical_hash(policy.model_dump(mode='json'))[:16]}"
            allowed_statuses = {"approve": {"pending", "revoked"}, "reject": {"pending", "revoked"},
                                "revoke": {"approved"}}
            consumption = repo.find(ApprovalConsumption, ApprovalConsumption.approval_id == approval.id)
            if consumption:
                run = get(repo, RecoveryActionRun, consumption.action_run_id)
                if operation == "revoke" and approval.status == "consumed" and run.dispatched_at is None:
                    allowed_statuses["revoke"].add("consumed")
                if operation == "approve":
                    allowed_statuses["approve"].clear()
            if (not binding_matches(action, approval) or action_row.version_id != version.id
                    or action.policy.policy_version != policy_version or now >= action.due_at
                    or not recipient_still_valid(repo, action, version) or not job_still_current(repo, plan, version)):
                error = RegistryError(409, "approval_binding_or_policy_changed")
            elif approval.status not in allowed_statuses[operation]:
                error = RegistryError(409, "invalid_approval_transition")
            else:
                approval.status = {"approve": "approved", "reject": "rejected", "revoke": "revoked"}[operation]
                approval.deciding_actor = principal.name
                approval.decided_at = now
                audit(repo, plan, principal.name, f"approval_{approval.status}",
                      {"approval_id": str(approval.id), "action_id": str(action.id), "payload_hash": approval.payload_hash})
                refresh(repo, plan, version, now)
                result = public_approval(approval, version)
    if error:
        raise error
    return result


def existing_plan(principal, plan_id):
    with session() as db:
        return TenantRepository(db, principal.tenant_id).get(RecoveryPlanRow, plan_id) is not None
