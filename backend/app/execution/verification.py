import asyncio
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select

from backend.app.agent.evidence import snapshot
from backend.app.core.identity import investigation_reader
from backend.app.db.session import session
from backend.app.execution import outbox, store
from backend.app.integrations.mcp_client import MCPClientError, SandboxMCPClient, server_urls
from backend.app.models.entities import Investigation, RecoveryPlanVersion, VerificationRun
from backend.app.recovery.registry import get
from backend.app.schemas.recovery import RecoveryPlan

EXPECTED = {
    "client_feedback_delay": "client_feedback_received",
    "candidate_followup_delay": "recruiter_followup_completed",
    "interview_scheduling_delay": "interview_confirmation_received",
    "offer_approval_delay": "offer_approval_recorded",
    "requirements_conflict": "requirements_clarified",
    "missed_recruiter_commitment": "recruiter_followup_completed",
}


def evaluate(category, records, intervention_at, job_id, execution_id, finding_id, application_ids=()):
    relevant = [record for record in records if record.timestamp > intervention_at]
    simulated = [record for record in relevant
                 if record.evidence_id.startswith("recruitment:synthetic_observations:")
                 and record.content.get("execution_id") == str(execution_id)
                 and record.content.get("finding_id") == str(finding_id)
                 and record.content.get("job_id") == str(job_id)]
    positive = [record for record in simulated if record.content.get("kind") == EXPECTED.get(category)]
    contradictions = [record for record in simulated if record.content.get("kind") == "contradictory_response"]
    if contradictions:
        return "contradictory", [*positive, *contradictions]
    if positive:
        return "resolved", positive
    # Ordinary MCP records must express a structured outcome for an affected application.
    if category == "interview_scheduling_delay":
        matching = [record for record in relevant if record.source_system == "calendar"
                    and record.content.get("application_id") in application_ids
                    and record.content.get("status") in {"scheduled", "completed"} and record.content.get("starts_at")]
    elif category in {"client_feedback_delay", "offer_approval_delay"}:
        stages = {"feedback_received"} if category == "client_feedback_delay" else {"offer_approved", "offer_declined"}
        matching = [record for record in relevant if record.evidence_id.startswith("recruitment:applications:")
                    and record.content.get("job_id") == str(job_id) and str(record.record_id) in application_ids
                    and record.content.get("stage") in stages]
    else:
        matching = []
    if matching:
        return "resolved", matching
    if any(record.content.get("kind") == "no_response" for record in simulated):
        return "unresolved", simulated
    return "insufficient_evidence", simulated


async def read(tenant, execution, condition):
    client = SandboxMCPClient(server_urls(), investigation_reader(tenant))
    job = str(execution.job_id)
    mapping = {
        "get_pipeline": "recruitment", "get_tasks": "recruitment", "list_interviews": "calendar",
        "search_emails": "communication", "get_job": "recruitment",
    }
    requests = [
        ("recruitment", "get_activities", {"job_id": job, "sandbox_execution_id": str(execution.id), "limit": 50}),
        (mapping[condition.source], condition.source, {"job_id": job}),
    ]
    outputs = await asyncio.gather(*(client.call(*request) for request in requests), return_exceptions=True)
    records = []
    unavailable = False
    for request, result in zip(requests, outputs, strict=True):
        if isinstance(result, Exception) or result.status != "ok":
            unavailable = True
        else:
            records.extend((request[1], record) for record in result.records)
            if result.next_offset is not None:
                try:
                    for _ in range(2):
                        if result.next_offset is None:
                            break
                        result = await client.call(request[0], request[1], {**request[2], "offset": result.next_offset})
                        if result.status != "ok":
                            unavailable = True
                            break
                        records.extend((request[1], row) for row in result.records)
                    if result.next_offset is not None:
                        unavailable = True
                except MCPClientError:
                    unavailable = True
    return records, unavailable


def verification_work(tenant, work_id, token):
    with session() as db, db.begin():
        row = outbox.fetch_claim(db, tenant, work_id, token, "running")
        if not row:
            return
        repo = store.scoped(db, tenant)
        plan, execution = store.lock_context(repo, row.execution_id)
        if execution.status == "cancelled":
            row.status = "done"
            return
        if plan.version != get(repo, RecoveryPlanVersion, execution.version_id).number:
            row.status = "done"
            store.transition(repo, execution, execution, "blocked", "verification_plan_superseded")
            return
        document = RecoveryPlan.model_validate(get(repo, RecoveryPlanVersion, execution.version_id).document)
        finding_id, attempt = UUID(row.data["finding_id"]), row.data["attempt"]
        condition = next(item for item in document.verification if item.finding_id == finding_id)
        decision = next(item for item in document.eligibility if item.finding_id == finding_id)
        runs = {item.action_id: item for item in store.run_rows(repo, execution)}
        timestamps = [runs[action.id].completed_at for action in document.actions
                      if action.action_type in store.INTERVENTIONS and finding_id in action.finding_ids and runs[action.id].status == "succeeded"
                      and runs[action.id].completed_at]
        if not timestamps:
            row.status = "done"
            store.aggregate(repo, execution)
            return
        baseline = min(timestamps)
        original = get(repo, Investigation, document.investigation_id)
        cited = {(ref.evidence_id, ref.snapshot_hash) for ref in decision.evidence}
        app_ids = set()
        for item in original.evidence:
            record = item["evidence"]
            if (record["evidence_id"], item["snapshot_hash"]) not in cited:
                continue
            if record["evidence_id"].startswith("recruitment:applications:"):
                app_ids.add(record["record_id"])
            if record["evidence_id"].startswith("calendar:interviews:"):
                app_ids.add(record["content"]["application_id"])

        db.expunge(execution)

    records, unavailable = asyncio.run(read(tenant, execution, condition))
    outcome, used = evaluate(decision.category, [record for _, record in records], baseline,
                             execution.job_id, execution.id, finding_id, app_ids)
    if unavailable and outcome not in {"resolved", "contradictory"}:
        outcome = "source_unavailable"
    with session() as db, db.begin():
        row = outbox.fetch_claim(db, tenant, work_id, token, "running")
        if not row:
            return
        repo = store.scoped(db, tenant)
        plan, execution = store.lock_context(repo, row.execution_id)
        if execution.status == "cancelled" or plan.version != document.version:
            row.status = "done"
            return
        when = store.now()
        clock_at = datetime.fromisoformat(row.data["clock_at"]) if row.data.get("clock_at") else when
        expired = clock_at > condition.deadline
        if expired and outcome == "resolved":
            # A response must have arrived before the verification boundary.
            timely = [record for record in used if record.timestamp <= condition.deadline]
            outcome, used = ("resolved", timely) if timely else ("unresolved", used)
        checked = [snapshot(record, when, method, uuid4()) for method, record in records]
        supported = [item.reference().model_dump(mode="json") for item in checked if item.evidence in used]
        run = repo.add(VerificationRun, execution_id=execution.id, finding_id=finding_id,
                       attempt=attempt, outcome=outcome, evidence=[item.model_dump(mode="json") for item in checked])
        row.status = "done"
        store.event(repo, execution, "verification_observed", finding_id=str(finding_id), attempt=attempt,
                    outcome=outcome, verification_id=str(run.id),
                    supporting_evidence=supported)
        if outcome != "resolved" and attempt < condition.max_attempts and not expired:
            next_due = min(condition.deadline, when + timedelta(hours=condition.retry_interval_hours))
            store.work(repo, "verify", f"verify:{execution.id}:{finding_id}:{attempt+1}", next_due,
                       execution=execution, data={"finding_id": str(finding_id), "attempt": attempt + 1})
        store.aggregate(repo, execution)
        if execution.status == "unresolved" and execution.cycle == 1:
            execution.followup = {"status": "requested", "reason": outcome, "next_cycle": 2}
            store.work(repo, "followup", f"followup:{execution.id}", when, execution=execution)
            store.event(repo, execution, "bounded_reinvestigation_requested", next_cycle=2)

        from backend.app.chat.notifications import publish

        publish(db, execution, run)
