import re
from collections import defaultdict
from datetime import datetime

from pydantic import ValidationError

from backend.app.agent.commitments import trace_commitments
from backend.app.agent.evidence import records_by_type, snapshot
from backend.app.agent.hypotheses import conflict_pairs, track
from backend.app.schemas.investigation import Contradiction, DraftFindings, EvidenceSnapshot, Finding

TRANSITIONS = {
    "client_feedback_delay": (
        "Client feedback exceeded its SLA",
        "An application exceeded the applicable elapsed-hour feedback SLA and a dated record reports pending feedback.",
    ),
    "candidate_followup_delay": (
        "Candidate follow-up is delayed",
        "A dated candidate communication reports that an agreed follow-up was missed or is overdue.",
    ),
    "interview_scheduling_delay": (
        "An interview is pending a scheduling handoff",
        "The calendar records a pending interview and a dated operational record describes an unresolved scheduling constraint.",
    ),
    "offer_approval_delay": (
        "Offer terms are awaiting approval",
        "An application is in offer review and a dated record explicitly reports an outstanding approval or unavailable approver.",
    ),
    "requirements_conflict": (
        "Job requirements need clarification",
        "The current job brief and a dated communication record an unresolved change in requirements.",
    ),
    "missed_recruiter_commitment": (
        "A recruiter follow-up missed its commitment",
        "An assigned open task is overdue and a dated communication reports that the promised follow-up did not arrive.",
    ),
}
FEEDBACK_CONFLICT = (r"marked feedback complete", r"(packet is missing|packet might belong to a different requisition)")


def _has_text(rows, pattern):
    return any(re.search(pattern, str(row.evidence.content.get("body", "")), re.IGNORECASE) for row in rows)


def _observations(groups):
    return [*groups["communication_messages"], *groups["activities"]]


def assessment_type(error):
    detail = error.split(":")[-1]
    return {
        "invalid_structured_output": "structural",
        "unretrieved_or_out_of_time_reference": "invalid_reference",
        "invalid_temporal_or_policy_basis": "invalid_calculation",
        "corroboration_missing": "missing_evidence",
        "contradictory_evidence": "contradiction",
    }.get(detail, "unsupported_semantics")


def validate_draft(raw: dict | None, state: dict) -> dict:
    actual = [EvidenceSnapshot.model_validate(row) for row in state["evidence"]]
    reference = datetime.fromisoformat(state["reference_time"])
    eligible = [
        row for row in actual if row.evidence.timestamp <= reference
        and snapshot(row.evidence, row.retrieved_at, row.tool, row.call_id).snapshot_hash == row.snapshot_hash
    ]
    hypotheses = track({**state, "evidence": [row.model_dump(mode="json") for row in eligible]})
    by_category = {item.category: item for item in hypotheses}
    by_ref = {(row.evidence.evidence_id, row.snapshot_hash): row for row in eligible}
    errors = []
    accepted = []
    contradictions = []

    def resolve(refs):
        keys = {(ref.evidence_id, ref.snapshot_hash) for ref in refs}
        if not keys <= by_ref.keys():
            existing = {(row.evidence.evidence_id, row.snapshot_hash) for row in actual}
            if keys <= existing and any(row.evidence.timestamp > reference for row in actual
                                        if (row.evidence.evidence_id, row.snapshot_hash) in keys):
                raise ValueError("invalid_temporal_or_policy_basis")
            raise ValueError("unretrieved_or_out_of_time_reference")
        return [by_ref[key] for key in sorted(keys)]

    snapshots = defaultdict(list)
    for row in eligible:
        snapshots[row.evidence.evidence_id].append(row)
    for versions in snapshots.values():
        if len({row.snapshot_hash for row in versions}) > 1 and versions[0].evidence.source_system != "calendar":
            contradictions.append(Contradiction(
                summary="The same source record returned different snapshots.",
                evidence=[row.reference() for row in versions[:6]],
            ))
    groups = records_by_type(eligible)
    observations = _observations(groups)
    complete = [row for row in observations if _has_text([row], FEEDBACK_CONFLICT[0])]
    different = [row for row in observations if _has_text([row], FEEDBACK_CONFLICT[1])]
    # A single message can report a discrepancy. Require distinct snapshots for a contradiction.
    conflict_pair = next(((left, right) for left in complete for right in different if left != right), None)
    semantic_conflicts = conflict_pairs(groups["communication_messages"])
    for category, pair in semantic_conflicts.items():
        contradictions.append(Contradiction(
            summary=f"Two messages disagree about {category.replace('_', ' ')} in the same thread.",
            evidence=[row.reference() for row in pair],
        ))
    if conflict_pair and "client_feedback_delay" not in semantic_conflicts:
        contradictions.append(Contradiction(
            summary="Reported feedback completion conflicts with the missing or disputed packet.",
            evidence=[row.reference() for row in conflict_pair],
        ))

    try:
        draft = DraftFindings.model_validate(raw)
    except ValidationError:
        draft = None
        errors.append("invalid_structured_output")

    if draft:
        for contradiction in draft.contradictions:
            try:
                rows = resolve(contradiction.evidence)
                keys = {(row.evidence.evidence_id, row.snapshot_hash) for row in rows}
                if not any({(ref.evidence_id, ref.snapshot_hash) for ref in known.evidence} <= keys
                           for known in contradictions):
                    errors.append("unsupported_contradiction")
            except ValueError as error:
                errors.append(str(error))

        categories = set()
        for proposed in draft.findings:
            try:
                resolve(proposed.evidence)
                if proposed.category in categories:
                    raise ValueError("duplicate_finding")
                categories.add(proposed.category)
                hypothesis = by_category.get(proposed.category)
                if hypothesis is None:
                    raise ValueError("claim_not_supported")
                if hypothesis.status == "contradicted":
                    raise ValueError("contradictory_evidence")
                if hypothesis.status != "supported":
                    raise ValueError("corroboration_missing")
            except ValueError as error:
                errors.append(f"{proposed.category}:{error}")

    # Confirm from the evidence rules, never from the risk signal or a model vote alone.
    source_versions = any(len(versions) > 1 and versions[0].evidence.source_system != "calendar"
                          for versions in snapshots.values())
    for hypothesis in hypotheses:
        if hypothesis.status != "supported" or source_versions:
            continue
        if hypothesis.category == "client_feedback_delay" and conflict_pair:
            continue
        supported = resolve(hypothesis.supporting)
        title, explanation = TRANSITIONS[hypothesis.category]
        accepted.append(Finding(
            category=hypothesis.category, summary=title, explanation=explanation,
            severity="medium", confidence="medium",
            evidence=hypothesis.supporting, excerpts=hypothesis.excerpts,
            timestamps=sorted({row.evidence.timestamp for row in supported}),
            affected_records=hypothesis.related_records,
        ))
    ordered = sorted(accepted, key=lambda item: min(item.timestamps))
    for index, finding in enumerate(ordered):
        finding.relationship = "primary" if index == 0 else "independent" if not any(
            ref in earlier.evidence for earlier in ordered[:index] for ref in finding.evidence
        ) else "secondary"

    health = "uncertain"
    jobs = groups["jobs"]
    job_status = jobs[0].evidence.content.get("status") if jobs else None
    if job_status == "paused" and not contradictions:
        health = "paused"
        if accepted:
            errors.append("confirmed_blocker_on_paused_job")
            accepted.clear()
    elif accepted:
        health = "blocked"
    elif draft and draft.health == "healthy" and not any(
        signal["kind"] not in {"stale_stage", "inactive_job"} for signal in state["risks"]
    ) and not contradictions and any(
        row.evidence.content.get("status") == "scheduled" for row in groups["interviews"]
    ):
        health = "healthy"
    elif draft and draft.health != "uncertain" and not contradictions:
        errors.append("pipeline_health_not_supported")

    return {
        "health": health,
        "findings": [finding.model_dump(mode="json") for finding in accepted],
        "contradictions": [item.model_dump(mode="json") for item in contradictions[:5]],
        "missing_information": [item.model_dump(mode="json") for item in draft.missing_information] if draft else [],
        "recommendations": [item.model_dump(mode="json") for item in draft.recommendations] if draft else [],
        "validation_errors": list(dict.fromkeys(errors)),
        "commitments": [item.model_dump(mode="json") for item in trace_commitments(groups["communication_messages"], reference)],
        "hypotheses": [item.model_dump(mode="json") for item in hypotheses],
    }
