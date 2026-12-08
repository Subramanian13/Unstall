"""Development-only controls for fictional external observations and the verification clock."""
import argparse
from uuid import UUID

from sqlalchemy import select

from backend.app.core.identity import AGENCY_SLUGS, fixture_id
from backend.app.db.session import session
from backend.app.execution import store
from backend.app.execution.verification import EXPECTED
from backend.app.models.entities import RecoveryExecution, RecoveryPlanVersion, ScheduledWork, SyntheticObservation, VerificationRun
from backend.app.recovery.registry import get
from backend.app.schemas.recovery import RecoveryPlan

EVENTS = set(EXPECTED.values()) | {"no_response", "contradictory_response", "late_response"}


def record(tenant, execution_id, finding_id, kind):
    if kind not in EVENTS:
        raise ValueError("unknown event")
    late = kind == "late_response"
    with session() as db, db.begin():
        repo = store.scoped(db, tenant)
        plan, execution = store.lock_context(repo, execution_id)
        version = get(repo, RecoveryPlanVersion, execution.version_id)
        document = RecoveryPlan.model_validate(version.document)
        if version.number != plan.version or execution.status in {"cancelled", "blocked", "expired", "resolved"}:
            raise ValueError("execution no longer accepts simulation events")
        condition = next((item for item in document.verification if item.finding_id == finding_id), None)
        decision = next((item for item in document.eligibility if item.finding_id == finding_id), None)
        if not condition or not decision:
            raise ValueError("finding has no verification contract")
        runs = {item.action_id for item in store.run_rows(repo, execution) if item.status == "succeeded"}
        if not any(action.id in runs and finding_id in action.finding_ids and action.action_type in store.INTERVENTIONS
                   for action in document.actions):
            raise ValueError("a successful intervention is required")
        if kind == "late_response":
            if not repo.find(VerificationRun, VerificationRun.execution_id == execution.id,
                             VerificationRun.finding_id == finding_id, VerificationRun.outcome != "resolved"):
                raise ValueError("late responses require an earlier unsuccessful verification")
            kind = EXPECTED[decision.category]
        elif kind not in {"no_response", "contradictory_response", EXPECTED.get(decision.category)}:
            raise ValueError("event does not match the verification contract")
        observation = repo.add(SyntheticObservation, execution_id=execution.id, job_id=execution.job_id,
                               finding_id=finding_id, kind=kind, body=f"Fictional sandbox {'late ' if late else ''}response: {kind}")
        return observation.id


def advance(tenant, execution_id):
    with session() as db, db.begin():
        get(store.scoped(db, tenant), RecoveryExecution, execution_id)
        rows = db.scalars(select(ScheduledWork).where(
            ScheduledWork.tenant_id == tenant, ScheduledWork.execution_id == execution_id,
            ScheduledWork.kind == "verify", ScheduledWork.status == "pending",
        ).with_for_update()).all()
        for row in rows:
            row.data = {**row.data, "clock_at": row.due_at.isoformat()}
            row.due_at = store.now()
        return len(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("agency", choices=AGENCY_SLUGS)
    parser.add_argument("execution", type=UUID)
    sub = parser.add_subparsers(dest="command", required=True)
    event = sub.add_parser("observe")
    event.add_argument("finding", type=UUID)
    event.add_argument("kind", choices=sorted(EVENTS))
    sub.add_parser("advance")
    args = parser.parse_args()
    tenant = fixture_id(args.agency)
    print(record(tenant, args.execution, args.finding, args.kind) if args.command == "observe"
          else advance(tenant, args.execution))


if __name__ == "__main__":
    main()
