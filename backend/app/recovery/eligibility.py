from datetime import datetime, timedelta
from uuid import UUID, uuid5

from backend.app.agent.evidence import snapshot
from backend.app.agent.validation import TRANSITIONS, validate_draft
from backend.app.agent.workflow import InvestigationWorkflow
from backend.app.schemas.investigation import EvidenceSnapshot, InvestigationResult
from backend.app.schemas.recovery import FindingEligibility

MAX_INVESTIGATION_AGE = timedelta(hours=24)
FUTURE_SKEW = timedelta(minutes=5)


def _key(ref):
    return (ref.evidence_id, ref.snapshot_hash)


def assess(tenant_id, job_id, result, stored_snapshots, persisted_at, current_reference, now):
    result = InvestigationResult.model_validate(result)
    if result.job_id != job_id:
        raise ValueError("investigation_job_mismatch")
    rows = [EvidenceSnapshot.model_validate(row) for row in stored_snapshots]
    index = {_key(row.reference()): row for row in rows}
    job_rows = [row for row in rows if row.evidence.evidence_id == f"recruitment:jobs:{job_id}"]
    all_state = {"evidence": stored_snapshots, "reference_time": result.reference_time.isoformat()}
    all_state["risks"] = InvestigationWorkflow.assess(all_state)
    whole = validate_draft(None, all_state)
    stale = (not -FUTURE_SKEW <= now - persisted_at <= MAX_INVESTIGATION_AGE
             or not -FUTURE_SKEW <= current_reference - result.reference_time <= MAX_INVESTIGATION_AGE)
    decisions = []

    for finding in result.findings:
        refs = [_key(ref) for ref in finding.evidence]
        reason = None
        outcome = "actionable"
        if result.health in {"healthy", "paused"} or result.status not in {"completed", "partial"}:
            outcome, reason = "not_actionable", "pipeline_or_investigation_not_actionable"
        elif finding.category not in TRANSITIONS:
            outcome, reason = "not_actionable", "unsupported_category"
        elif stale:
            outcome, reason = "requires_reinvestigation", "investigation_stale"
        elif not refs or any(ref not in index for ref in refs) or not job_rows:
            outcome, reason = "requires_reinvestigation", "snapshot_missing"
        else:
            cited = [index[ref] for ref in refs]
            if any(
                snapshot(row.evidence, row.retrieved_at, row.tool, row.call_id).snapshot_hash != row.snapshot_hash
                or row.evidence.content.get("job_id", str(job_id)) != str(job_id)
                or row.evidence.timestamp > result.reference_time
                or not -FUTURE_SKEW <= now - row.retrieved_at <= MAX_INVESTIGATION_AGE
                for row in cited
            ):
                outcome, reason = "requires_reinvestigation", "snapshot_scope_integrity_or_freshness"
            elif any(contradiction for contradiction in result.contradictions + finding.contradictions
                     if {_key(ref) for ref in contradiction.evidence} & set(refs)):
                outcome, reason = "requires_human_review", "unresolved_material_contradiction"
            else:
                # Use only cited evidence plus job ownership context. Never supply unrelated observations as proof.
                unique = {_key(row.reference()): row for row in [*job_rows, *cited]}
                state = {"evidence": [row.model_dump(mode="json") for row in unique.values()],
                         "reference_time": result.reference_time.isoformat()}
                state["risks"] = InvestigationWorkflow.assess(state)
                checked = validate_draft(None, state)
                supported = next((row for row in checked["findings"] if row["category"] == finding.category), None)
                if supported is None or not any(row["category"] == finding.category for row in whole["findings"]):
                    outcome, reason = "requires_reinvestigation", "claim_failed_current_evidence_rules"
                elif finding.category == "candidate_followup_delay" and not any(
                    item["outcome"] == "explicitly_missed" and item["noncompletion_evidence"] is not None
                    and {(ref["evidence_id"], ref["snapshot_hash"]) for ref in item["source_evidence"]}
                    <= {(ref["evidence_id"], ref["snapshot_hash"]) for ref in supported["evidence"]}
                    for item in checked["commitments"]
                ):
                    outcome, reason = "requires_human_review", "external_followup_deadline_needs_confirmation"
        decisions.append(FindingEligibility(
            finding_id=uuid5(result.id, f"{tenant_id}:{job_id}:{finding.category}"), category=finding.category,
            outcome=outcome, reasons=[reason or "scoped_fresh_claim_revalidated"], evidence=finding.evidence,
        ))
    if not decisions:
        refs = [ref for conflict in result.contradictions for ref in conflict.evidence]
        for item in result.commitments:
            if item.outcome == "insufficient_evidence" and "nonreceipt_before_verified_deadline" in item.ambiguity:
                refs.extend(item.source_evidence)
        refs = [ref for ref in refs if _key(ref) in index
                and snapshot(index[_key(ref)].evidence, index[_key(ref)].retrieved_at,
                             index[_key(ref)].tool, index[_key(ref)].call_id).snapshot_hash == ref.snapshot_hash]
        material = result.health == "uncertain" and not stale and bool(refs)
        outcome = "requires_human_review" if material else "not_actionable"
        decisions.append(FindingEligibility(
            finding_id=uuid5(result.id, "no-confirmed-blocker"), category="no_confirmed_blocker",
            outcome=outcome, reasons=["material_unresolved_evidence" if material else f"pipeline_{result.health}"],
            evidence=refs if material else [],
        ))
    return decisions
