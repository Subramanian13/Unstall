from datetime import timedelta
from uuid import uuid4

import pytest

from backend.app.agent.hypotheses import track
from backend.app.agent.validation import assessment_type, validate_draft
from backend.app.agent.workflow import InvestigationWorkflow, new_state
from backend.app.agent.config import AgentSettings
from backend.app.agent.evidence import merge_evidence
from backend.app.schemas.investigation import DraftFindings
from backend.app.services.fixtures import REFERENCE_TIME
from backend.app.services.investigations import InvestigationError, check_versions
from backend.tests.test_agent_units import evidence


def state_for(*rows):
    state = new_state(uuid4(), uuid4(), uuid4(), REFERENCE_TIME, AgentSettings())
    state["evidence"] = merge_evidence([], list(rows))
    state["risks"] = InvestigationWorkflow.assess(state)
    return state


def draft(**fields):
    return DraftFindings(**{"health": "uncertain", "findings": [], "contradictions": [],
                            "missing_information": [], "recommendations": [], **fields}).model_dump(mode="json")


def message(body, offset, thread="thread", state="received"):
    recruiter, recipient = "recruiter@fixture.invalid", "candidate@candidate.invalid"
    sender, receiver = (recruiter, recipient) if state == "historical_outbound" else (recipient, recruiter)
    return evidence("communication_messages", {"body": body, "thread_id": thread, "state": state,
                                               "sender": sender, "recipient": receiver},
                    REFERENCE_TIME + timedelta(hours=offset), "communication")


def overdue_task():
    return evidence("tasks", {"status": "open", "title": "Deliver credential packet",
                              "due_at": (REFERENCE_TIME-timedelta(hours=32)).isoformat()},
                    REFERENCE_TIME-timedelta(hours=60))


def test_paraphrased_commitment_requires_same_subject_and_later_reply():
    promise = message("Count on me to deliver the credential packet within 24 hours.", -61,
                      state="historical_outbound")
    reply = message("The credential packet has not come through.", -10)
    scoped = state_for(overdue_task(), promise, reply)
    result = validate_draft(draft(), scoped)
    assert result["findings"][0]["category"] == "missed_recruiter_commitment"
    assert len(result["findings"][0]["excerpts"]) == 2
    assert not validate_draft(draft(), state_for(overdue_task(), promise, message(
        "The credential packet has not come through.", -10, thread="unrelated"
    )))["findings"]
    assert not validate_draft(draft(), state_for(overdue_task(), promise, message(
        "The credential packet has not come through.", -70
    )))["findings"]


def test_multiple_requirements_and_partial_finding_survive_structural_error():
    job = evidence("jobs", {"status": "open", "requirements": "Night rotation optional."})
    application = evidence("applications", {"stage": "feedback"}, REFERENCE_TIME-timedelta(hours=95))
    policy = evidence("client_policies", {"feedback_sla_hours": 48}, source="knowledge")
    pending = message("The evaluation has not been submitted.", -4)
    state = state_for(job, application, policy, pending, overdue_task())
    tracked = {item.category: item for item in track(state)}
    assert tracked["client_feedback_delay"].status == "supported"
    assert tracked["missed_recruiter_commitment"].status == "partially_supported"
    assert "dated recruiter commitment" in tracked["missed_recruiter_commitment"].missing
    result = validate_draft(None, state)
    assert result["findings"][0]["category"] == "client_feedback_delay"
    assert assessment_type(result["validation_errors"][0]) == "structural"


def test_missing_evidence_reinvestigates_once_per_snapshot_and_structural_repairs():
    workflow = InvestigationWorkflow(None, None, AgentSettings())
    task = overdue_task()
    state = state_for(task)
    state["draft"] = draft(findings=[{"category": "missed_recruiter_commitment",
        "evidence": [task.reference()], "severity": "medium", "confidence": "medium"}])
    first = workflow.validate(state)
    assert first["trace"][-1]["node"] == "reinvestigate"
    assert first["reinvestigating"]
    assert workflow.validate({**state, **first})["next_node"] == "finalize"
    structural = workflow.validate({**state, "draft": None})
    assert structural["trace"][-1]["failure_types"] == ["structural"]
    assert structural["next_node"] == "prepare"
    assert workflow.prepare({**state, **structural})["trace"][-1]["phase"] == "repair"


def test_semantic_contradiction_blocks_confirmation():
    job = evidence("jobs", {"status": "open", "requirements": "Standard"})
    app = evidence("applications", {"stage": "offer_review"}, REFERENCE_TIME-timedelta(days=4))
    result = validate_draft(draft(), state_for(
        job, app, message("The draft terms are still awaiting approval.", -15),
        message("The committee marked this rate cleared.", -12),
        message("The exact rate remains unapproved.", -11),
    ))
    assert not result["findings"] and len(result["contradictions"]) == 1


def test_context_compacts_redundant_signals_and_keeps_exact_snapshots():
    state = state_for(message("The exact rate remains unapproved.", -11))
    state["risks"] = [{"kind": "overdue_task", "observed": "something", "basis": []}] * 5
    state["trace"] = [{"node": "tool", "tool": "search_emails", "outcome": "ok",
                       "next_offset": 4, "strategy": "recent", "duration_ms": 50}]
    payload = InvestigationWorkflow(None, None, AgentSettings()).payload(state)
    assert len(payload["risks"]) == 1
    assert "duration_ms" not in payload["prior_tool_outcomes"]["search_emails"][0]
    assert payload["prior_tool_outcomes"]["search_emails"][0]["next_offset"] == 4
    assert payload["evidence"][0]["snapshot_hash"] == state["evidence"][0]["snapshot_hash"]


def test_budget_and_checkpoint_version_gates():
    state = state_for()
    check_versions(state)
    with pytest.raises(InvestigationError, match="checkpoint_version_mismatch"):
        check_versions({**state, "validator_version": "legacy"})
    workflow = InvestigationWorkflow(None, None, AgentSettings(max_input_tokens=5))
    assert workflow.prepare(state)["termination_reason"] == "token_budget_exhausted"


def test_heldout_labels_are_frozen_and_not_in_seed_rows():
    from scripts.heldout_cases import frozen_labels, generate
    labels = frozen_labels()
    rows = generate()
    assert len(labels["cases"]) == 30
    expected = {case["job_id"] for case in labels["cases"]}
    assert expected == {str(row["id"]) for kind, row in rows if kind == "jobs"}
    assert all("expected" not in row and "support" not in row for _, row in rows)
