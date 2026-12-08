from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from backend.app.agent.commitments import trace_commitments
from backend.app.recovery.contracts import dependency_order
from backend.app.recovery.policy import config, decide, duplicates
from backend.app.schemas.recovery import ActionProposal, FindingEligibility
from backend.app.core.identity import fixture_id
from backend.tests.test_agent_units import evidence

NOW = datetime(2026, 11, 24, 16, tzinfo=UTC)


def mail(body, hours, outbound=False):
    first, second = "recruiter@fixture.invalid", "person@candidate.invalid"
    return evidence("communication_messages", {
        "body": body, "thread_id": "scope", "state": "historical_outbound" if outbound else "received",
        "sender": first if outbound else second, "recipient": second if outbound else first,
    }, NOW + timedelta(hours=hours), "communication")


def test_nonreceipt_must_follow_verified_zoned_deadline():
    promise = mail("I will send the screening packet by 2026-11-24T09:00:00-05:00.", -10, True)
    early = mail("I still don't have the screening packet.", -3)
    late = mail("I still don't have the screening packet.", -1)
    precutoff = trace_commitments([promise, early], NOW)[0]
    assert precutoff.outcome == "overdue_completion_unknown"
    assert precutoff.promised_deadline.hour == 14
    assert "nonreceipt_before_verified_deadline" in precutoff.ambiguity
    at_deadline = mail("I still don't have the screening packet.", -2)
    assert trace_commitments([promise, at_deadline], NOW)[0].outcome == "overdue_completion_unknown"
    assert trace_commitments([promise, early], NOW - timedelta(hours=2, minutes=30))[0].outcome == "not_yet_due"
    assert trace_commitments([promise, late], NOW)[0].outcome == "explicitly_missed"
    vague = mail("I will send the screening packet tomorrow.", -9, True)
    assert trace_commitments([vague, late], NOW)[0].outcome == "insufficient_evidence"


def test_reschedule_cancellation_and_later_completion_are_respected():
    promise = mail("I will send the screening packet within 2 hours.", -10, True)
    later = mail("I still don't have the screening packet.", -4)
    moved = mail("Rescheduled the screening packet to 2026-11-25T09:00:00Z.", -6, True)
    result = trace_commitments([promise, later, moved], NOW)
    assert [item.outcome for item in result] == ["cancelled_or_superseded", "not_yet_due"]
    completed = mail("I received the screening packet.", -1)
    assert trace_commitments([promise, later, completed], NOW)[0].outcome == "completed"
    cancelled = mail("The screening packet is no longer needed.", -2)
    assert trace_commitments([promise, later, cancelled], NOW)[0].outcome == "cancelled_or_superseded"


def test_cyclic_dependencies_and_duplicate_open_tasks():
    source = uuid4()
    proposal = ActionProposal(action_type="SCHEDULE_VERIFICATION", finding_id=source, depends_on=[1])
    followup = ActionProposal(action_type="CREATE_INTERNAL_TASK", finding_id=source, depends_on=[0])
    with pytest.raises(ValueError, match="cyclic_dependencies"):
        dependency_order([proposal, followup])
    assert duplicates("CREATE_INTERNAL_TASK", "Follow up on client feedback", [
        {"status": "open", "title": "Follow up on client feedback"}], "n", set()) == "exact_duplicate_open_task"
    assert duplicates("CREATE_INTERNAL_TASK", "Follow up on client feedback", [
        {"status": "open", "title": "Follow up on client feedback today"}], "n", set()) == "similar_open_task_requires_review"


def test_most_restrictive_policy_and_missing_policy():
    agency = "meridian-search"
    args = dict(settings=config(), tenant=str(fixture_id(agency)), action_type="SEND_CLIENT_EMAIL",
                actor_can_plan=True, eligibility=FindingEligibility(
                    finding_id=uuid4(), category="client_feedback_delay", outcome="actionable", reasons=[], evidence=[]),
                current=True, target_valid=True, duplicate=None, due_at=NOW + timedelta(hours=1), now=NOW)
    assert decide(company=str(fixture_id(f"{agency}/client/0")), **args).outcome == "approval_required"
    assert decide(company=str(fixture_id(f"{agency}/client/2")), **args).outcome == "denied"
    assert decide(company=str(uuid4()), **args).outcome == "requires_review"
    assert decide(company=str(fixture_id(f"{agency}/client/0")), **{**args, "target_valid": False}).outcome == "denied"


def test_unauthorized_action_type_cannot_parse():
    with pytest.raises(ValueError):
        ActionProposal(action_type="REJECT_CANDIDATE", finding_id=uuid4())
