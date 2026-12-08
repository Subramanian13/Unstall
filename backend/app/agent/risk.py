from datetime import datetime, timedelta

from backend.app.agent.evidence import records_by_type
from backend.app.schemas.investigation import EvidenceSnapshot, RiskSignal


def assess_risk(evidence: list[EvidenceSnapshot], reference: datetime) -> list[RiskSignal]:
    groups = records_by_type([row for row in evidence if row.evidence.timestamp <= reference])
    jobs = groups["jobs"]
    if not jobs:
        return []

    risks = []

    def add(kind, observed, *basis):
        risks.append(RiskSignal(kind=kind, observed=observed, basis=[row.reference() for row in basis]))

    job = jobs[0]
    if job.evidence.content.get("status") == "paused":
        add("recorded_pause", "The job record is paused.", job)
        return risks
    if job.evidence.content.get("status") == "closed":
        add("closed_job", "The job record is closed.", job)
        return risks
    if reference - job.evidence.timestamp >= timedelta(days=14):
        add("inactive_job", "The job was last updated at least 14 elapsed days ago.", job)

    policies = groups["client_policies"] or groups["agency_policies"]
    for application in groups["applications"]:
        stage = application.evidence.content.get("stage")
        elapsed = reference - application.evidence.timestamp
        if stage == "feedback" and policies:
            policy = policies[0]
            hours = policy.evidence.content.get("feedback_sla_hours")
            if type(hours) is int and hours > 0 and elapsed.total_seconds() / 3600 > hours:
                add("feedback_sla_elapsed",
                    f"Feedback stage age is {elapsed.total_seconds() / 3600:g} elapsed hours against a {hours}-hour SLA.",
                    application, policy)
        elif stage in {"scheduling", "offer_review"}:
            add(f"{stage}_observed", f"An application is recorded in {stage}.", application)
        if elapsed >= timedelta(days=7):
            add("stale_stage", "Application stage age is at least seven elapsed days.", application)

    for task in groups["tasks"]:
        if task.evidence.content.get("status") == "open":
            try:
                due_at = datetime.fromisoformat(task.evidence.content.get("due_at", ""))
            except (TypeError, ValueError):
                continue
            if due_at.tzinfo is not None and due_at < reference:
                add("overdue_task", "An open task has a due time before the reference timestamp.", task)

    for interview in groups["interviews"]:
        if interview.evidence.content.get("status") == "pending":
            add("pending_interview", "An interview request is recorded as pending.", interview)
    return risks
