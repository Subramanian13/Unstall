import hashlib
import json
from collections.abc import Callable
from uuid import uuid4

from sqlalchemy import func, select

from backend.app.core.identity import Principal
from backend.app.db.session import session
from backend.app.models.entities import AuditEvent
from backend.app.repositories.tenant import TenantRepository
from backend.app.schemas.evidence import ToolResult
from backend.app.services.evidence import json_value


def run_action(
    principal: Principal,
    operation: str,
    key: str,
    payload: dict,
    action: Callable[[TenantRepository], ToolResult],
) -> ToolResult:
    encoded = json.dumps(json_value.dump_python(payload, mode="json"), sort_keys=True, separators=(",", ":"))
    fingerprint = hashlib.sha256(encoded.encode()).hexdigest()
    attempt_id = uuid4()
    metadata = dict(
        actor=principal.name, operation=operation, idempotency_key=key,
        payload_hash=fingerprint, attempt_id=attempt_id,
    )

    def audit(repo: TenantRepository, outcome: str, details: dict):
        repo.add(AuditEvent, **metadata, outcome=outcome, details=details)

    with session() as db, db.begin():
        audit(TenantRepository(db, principal.tenant_id), "attempted", {})

    try:
        with session() as db, db.begin():
            repo = TenantRepository(db, principal.tenant_id)
            if "write" not in principal.scopes:
                result = ToolResult(status="forbidden", detail="Write scope required")
                audit(repo, "denied", {"status": result.status})
                return result

            lock_key = json.dumps([str(principal.tenant_id), principal.name, operation, key])
            db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0))))
            prior = repo.find(
                AuditEvent, AuditEvent.actor == principal.name, AuditEvent.operation == operation,
                AuditEvent.idempotency_key == key, AuditEvent.outcome == "succeeded",
            )
            if prior is not None:
                if prior.payload_hash != fingerprint:
                    result = ToolResult(status="conflict", detail="Idempotency key already used for another payload")
                    audit(repo, "denied", {"status": result.status})
                    return result
                result = ToolResult.model_validate(prior.details["response"]).model_copy(update={"replayed": True})
                audit(repo, "replayed", {"status": result.status})
                return result

            result = action(repo)
            if result.status == "ok":
                audit(repo, "succeeded", {"response": result.model_dump(mode="json")})
            else:
                audit(repo, "denied", {"status": result.status})
            return result
    except Exception:
        with session() as db, db.begin():
            audit(TenantRepository(db, principal.tenant_id), "failed", {"status": "internal_error"})
        raise
