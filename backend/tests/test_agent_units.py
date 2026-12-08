from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from backend.app.agent.config import AgentSettings, FixedClock, evaluation_clock
from backend.app.agent.evidence import merge_evidence, model_evidence, snapshot
from backend.app.agent.risk import assess_risk
from backend.app.agent.validation import validate_draft
from backend.app.agent.workflow import new_state
from backend.app.schemas.evidence import Evidence
from backend.app.schemas.investigation import DraftFindings
from backend.app.services.fixtures import REFERENCE_TIME


def evidence(kind, body, when=REFERENCE_TIME, source="recruitment", record=None):
    record = record or uuid4()
    return snapshot(Evidence(
        evidence_id=f"{source}:{kind}:{record}", source_system=source, record_id=record,
        timestamp=when, content=body,
    ), datetime.now(UTC), "test", uuid4())


def test_clocks(monkeypatch):
    monkeypatch.delenv("UNSTALL_FIXTURE_REFERENCE", raising=False)
    monkeypatch.delenv("UNSTALL_AGENT_CLOCK", raising=False)
    assert evaluation_clock().now() == REFERENCE_TIME
    shifted = REFERENCE_TIME.astimezone(UTC) + timedelta(days=2)
    assert evaluation_clock(shifted).now() == shifted
    with pytest.raises(ValueError):
        FixedClock(shifted.replace(tzinfo=None)).now()


def test_risk_uses_client_elapsed_sla_and_excludes_future_tasks():
    job = evidence("jobs", {"status": "open"})
    application = evidence("applications", {"stage": "feedback"}, REFERENCE_TIME - timedelta(hours=36))
    agency = evidence("agency_policies", {"feedback_sla_hours": 12}, source="knowledge")
    client = evidence("client_policies", {"feedback_sla_hours": 48}, source="knowledge")
    task = evidence("tasks", {"status": "open", "due_at": REFERENCE_TIME.isoformat()},
                    REFERENCE_TIME + timedelta(seconds=1))
    assert not assess_risk([job, application, agency, client, task], REFERENCE_TIME)
    assert assess_risk([job, application, agency], REFERENCE_TIME)[0].kind == "feedback_sla_elapsed"
    assert assess_risk([job, application], REFERENCE_TIME) == []


def test_evidence_registry_keeps_conflicting_snapshots_and_deduplicates_retrievals():
    id_ = uuid4()
    first = evidence("jobs", {"status": "open"}, record=id_)
    second = evidence("jobs", {"status": "paused"}, record=id_)
    replay = snapshot(first.evidence, datetime.now(UTC), "get_job", uuid4())
    merged = merge_evidence([], [first, second, replay])
    assert len(merged) == 2 and merged[0]["call_id"] == str(first.call_id)
    current = new_state(uuid4(), uuid4(), id_, REFERENCE_TIME, AgentSettings())
    state = {**current, "evidence": merged}
    draft = DraftFindings(health="paused", findings=[], contradictions=[],
                          missing_information=[], recommendations=[])
    validated = validate_draft(draft.model_dump(mode="json"), state)
    assert validated["health"] == "uncertain" and len(validated["contradictions"]) == 1


def test_model_evidence_removes_direct_candidate_contact_fields_and_future_observations():
    candidate = evidence("candidates", {"name": "Private Name", "email": "x@candidate.invalid", "focus": "test"})
    future = evidence("activities", {"body": "future"}, REFERENCE_TIME + timedelta(seconds=1))
    rows = model_evidence(merge_evidence([], [candidate, future]), REFERENCE_TIME)
    assert len(rows) == 1 and rows[0]["content"] == {}


def test_negative_scoring_does_not_infer_evidence_correctness_from_citation_existence():
    from scripts.evaluate_investigations import score
    row = {"job_id": "1", "label": "healthy", "predicted": ["client_feedback_delay"], "health": "blocked",
           "scorable": True, "valid_citations": 1, "citations": 1,
           "metrics": {"tool_calls": 2, "duration_ms": 12, "input_tokens": 10, "output_tokens": 5,
                       "estimated_cost_usd": 0.001}}
    measured = score([row], {})
    assert measured["citation_validity"] == 1
    assert measured["independent_evidence_support_correctness"] is None
    assert measured["healthy_false_positive_rate"] == 1
    reviewed = score([row], {"1": {"client_feedback_delay": False}})
    assert reviewed["independent_evidence_support_correctness"] == 0


async def test_openai_tool_and_structured_output_wire_contract(monkeypatch):
    import json

    import httpx
    from langchain_openai import ChatOpenAI

    from backend.app.agent.model import OpenAIInvestigator

    monkeypatch.setenv("OPENAI_API_KEY", "test-key-for-mock-transport")
    settings = AgentSettings()
    captured = []

    def respond(request):
        body = json.loads(request.content)
        captured.append(body)
        message = {"role": "assistant", "content": None}
        if "tools" in body:
            message["tool_calls"] = [{
                "id": "call_example", "type": "function",
                "function": {"name": "get_activities", "arguments": "{}"},
            }]
        else:
            message["content"] = json.dumps({
                "health": "uncertain", "findings": [], "contradictions": [],
                "missing_information": [], "recommendations": [],
            })
        return httpx.Response(200, json={
            "id": "chatcmpl-test", "object": "chat.completion", "created": 1, "model": settings.model,
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if "tools" in body else "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        investigator = OpenAIInvestigator(settings)
        investigator.chat = ChatOpenAI(
            model=settings.model, use_responses_api=False, max_retries=0, http_async_client=http,
        )
        selection = await investigator.respond("plan", {"reference_time": REFERENCE_TIME.isoformat()}, [{
            "type": "function", "function": {"name": "get_activities", "description": "Read activities",
                                            "parameters": {"type": "object", "properties": {}}},
        }], 200)
        synthesis = await investigator.respond("synthesize", {}, [], 200)
    assert selection.calls == [{"name": "get_activities", "args": {}}]
    assert synthesis.draft.health == "uncertain"
    assert selection.usage == synthesis.usage == (20, 10)
    assert all(body["max_completion_tokens"] == 200 for body in captured)
    assert captured[1]["response_format"]["type"] == "json_schema"


@pytest.mark.parametrize(("body", "supported"), [
    ("I have another process moving and would need a firm date before I can hold more time.", False),
    ("The promised follow-up never arrived.", True),
])
def test_candidate_delay_requires_evidence_of_a_missed_followup(body, supported):
    row = evidence("communication_messages", {
        "state": "received", "sender": "candidate@candidate.invalid", "body": body,
    }, source="communication")
    state = new_state(uuid4(), uuid4(), uuid4(), REFERENCE_TIME, AgentSettings())
    state["evidence"] = merge_evidence([], [row])
    draft = DraftFindings(
        health="blocked",
        findings=[{"category": "candidate_followup_delay", "evidence": [row.reference()],
                   "severity": "medium", "confidence": "medium"}],
        contradictions=[], missing_information=[], recommendations=[],
    )
    result = validate_draft(draft.model_dump(mode="json"), state)
    assert bool(result["findings"]) is supported
