from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from backend.app.execution.verification import evaluate
from backend.app.recovery.contracts import dependency_justified


def test_dependencies_require_same_finding_and_operational_prerequisite():
    finding, unrelated, recipient = uuid4(), uuid4(), uuid4()
    task = SimpleNamespace(finding_ids=[finding], action_type="CREATE_INTERNAL_TASK")
    draft = SimpleNamespace(finding_ids=[finding], action_type="PREPARE_EMAIL_DRAFT",
                            intended_target_id=recipient, payload=SimpleNamespace(audience="client"))
    assert dependency_justified("SCHEDULE_VERIFICATION", [finding], recipient, task)
    assert not dependency_justified("SCHEDULE_VERIFICATION", [unrelated], recipient, task)
    assert not dependency_justified("CREATE_INTERNAL_NOTE", [finding], recipient, task)
    assert dependency_justified("SEND_CLIENT_EMAIL", [finding], recipient, draft)
    assert not dependency_justified("SEND_CLIENT_EMAIL", [finding], uuid4(), draft)
    assert not dependency_justified("SEND_CANDIDATE_EMAIL", [finding], recipient, draft)


def test_recruiter_task_completion_and_unrelated_responses_cannot_resolve():
    when = datetime.now(UTC)
    job, execution, finding = uuid4(), uuid4(), uuid4()
    fresh = when + timedelta(seconds=1)
    fields = {"job_id": str(job), "execution_id": str(execution), "finding_id": str(finding)}
    task = SimpleNamespace(evidence_id="recruitment:tasks:test", source_system="recruitment",
                           timestamp=fresh, content={"status": "completed", **fields})
    observation = SimpleNamespace(evidence_id="recruitment:synthetic_observations:test", source_system="recruitment",
                                  timestamp=fresh, content={**fields, "kind": "recruiter_followup_completed"})
    outcome = lambda rows: evaluate("missed_recruiter_commitment", rows, when, job, execution, finding)[0]
    assert outcome([task]) == "insufficient_evidence"
    assert outcome([task, observation]) == "resolved"
    contradiction = SimpleNamespace(**{**vars(observation), "content": {**fields, "kind": "contradictory_response"}})
    assert outcome([observation, contradiction]) == "contradictory"
    observation.content["finding_id"] = str(uuid4())
    assert outcome([observation]) == "insufficient_evidence"
    observation.content["finding_id"] = str(finding)
    observation.timestamp = when
    assert outcome([observation]) == "insufficient_evidence"
