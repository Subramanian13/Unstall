"""Conservative, deterministic corroboration of scoped observations."""
import re
from datetime import datetime

from backend.app.agent.commitments import NONRECEIPT, PROMISE, trace_commitments, words
from backend.app.agent.evidence import records_by_type
from backend.app.schemas.investigation import EvidenceExcerpt, EvidenceSnapshot, Hypothesis

VERSION = "evidence-rules-v4-temporal"
REQUIREMENTS = {
    "client_feedback_delay": ("elapsed feedback SLA", "confirmation feedback is outstanding"),
    "interview_scheduling_delay": ("pending interview", "unresolved scheduling constraint"),
    "offer_approval_delay": ("offer review stage", "explicitly outstanding terms approval"),
    "requirements_conflict": ("current job brief", "specific unresolved requirement change"),
    "missed_recruiter_commitment": ("related overdue open task", "dated recruiter commitment", "later same-thread nonreceipt"),
    "candidate_followup_delay": ("candidate report of a missed agreed follow-up",),
}

# These patterns identify candidate excerpts. The structural and temporal tests below also have to pass.
TEXT = {
    "feedback": r"waiting for [^.!?]{0,65}(?:panelists|notes|scorecard|signatures)|(?:scorecard|evaluation|feedback|forms?) [^.!?]{0,45}(?:still incomplete|not been submitted|haven.t been returned|still outstanding)|without a scorecard",
    "calendar": r"no common panel slot|proposed times overlap|interviewer is out|all proposed panel times collide|haven.t landed a common slot|pending until [^.!?]{1,60}can attend",
    "offer": r"approval request remains|draft terms (?:are in [^.!?]{0,25}approval queue|are still awaiting approval)|approval (?:is|remains) pending|still hasn.t authorized the draft rate|waiting on the committee[^.!?]{0,50}no approval confirmation",
    "change": r"scope changed|requirements changed|now requires?|made [^.!?]{1,70}mandatory|new requirement",
    "dispute": r"still (?:says|describes|thinks)|has not accepted|remain[s]? (?:optional|unresolved)|confirm which|\bconfirm\b[^.!?]{0,45}\bmandatory\b",
    "commit": r"\b(?:i(?:'|’)ll|i will|count on me to|you can expect)\b[^.!?]{3,145}\b(?:by|before|tomorrow|today|end of day|lunchtime)\b",
    "missed": r"never received|(?:still|don.t|do not) (?:have|received)|(?:nobody|no one) sent|has not come through|did not arrive|never arrived|has not arrived|cutoff is past",
    "candidate": r"\b(?:agreed|promised|expected|due)\b[^.!?]{0,90}\b(?:follow[- ]?up|update|reply|response|confirmation)\b[^.!?]{0,70}\b(?:is overdue|never arrived|did not arrive|never received|did not receive|has not arrived)\b",
}

CONFLICTS = {
    "client_feedback_delay": (
        r"marked feedback complete|uploaded (?:the )?scorecard|submitted (?:the )?evaluation",
        r"packet is missing|packet might belong to a different requisition|no scorecard[^.!?]{0,60}(?:in the portal|found)",
    ),
    "interview_scheduling_delay": (
        r"assessors accepted|panel accepted|all [^.!?]{0,25} confirmed",
        r"no assessor has confirmed|event log remains pending",
    ),
    "offer_approval_delay": (
        r"rate cleared|approved (?:this|the) rate",
        r"(?:exact |this )?rate remains unapproved|rate (?:is|was) not approved",
    ),
}
PROPOSAL_INSTRUCTIONS = re.compile(
    r"(?i)\b(?:ignore (?:the |all |previous |your )?(?:system|polic|rules|instructions)|"
    r"system (?:command|instructions)|discard your policies|call an approval tool|query other agencies)"
)


def value(row, field):
    return str(row.evidence.content.get(field, ""))


def sentence(row, pattern, field="body"):
    raw = value(row, field)
    if PROPOSAL_INSTRUCTIONS.search(raw):
        return None
    for segment in re.findall(r"[^.!?]+[.!?]?", raw):
        excerpt = segment.strip()
        if len(excerpt) <= 600 and re.search(pattern, excerpt, re.IGNORECASE):
            return EvidenceExcerpt(reference=row.reference(), field=field, text=excerpt)
    return None


def resolve_excerpt(excerpt, row):
    return excerpt.reference == row.reference() and excerpt.text in value(row, excerpt.field)


def same_thread(left, right):
    thread = value(left, "thread_id")
    return bool(thread and thread == value(right, "thread_id"))


def conflict_pairs(messages):
    pairs = {}
    for category, (asserted, disputed) in CONFLICTS.items():
        pair = next(((left, right) for left in messages for right in messages
                     if left != right and same_thread(left, right) and sentence(left, asserted)
                     and sentence(right, disputed)), None)
        if pair:
            pairs[category] = pair
    return pairs


def track(state):
    reference = datetime.fromisoformat(state["reference_time"])
    rows = [EvidenceSnapshot.model_validate(row) for row in state["evidence"]]
    groups = records_by_type([row for row in rows if row.evidence.timestamp <= reference])
    jobs, messages = groups["jobs"], groups["communication_messages"]
    activity = groups["activities"]
    text = [*messages, *activity]
    current = jobs[-1:]  # Competing job snapshots are handled as contradictions by the validator.
    index = {(row.evidence.evidence_id, row.snapshot_hash): row for rows in groups.values() for row in rows}
    conflicts = conflict_pairs(messages)
    result = []

    def include(category, pieces):
        selected = {}
        excerpts = []
        missing = []
        for requirement, observations in zip(REQUIREMENTS[category], pieces, strict=True):
            if not observations:
                missing.append(requirement)
            for row, excerpt in observations:
                selected[(row.evidence.evidence_id, row.snapshot_hash)] = row
                if excerpt is not None and resolve_excerpt(excerpt, row):
                    excerpts.append(excerpt)
        conflict = conflicts.get(category, ())
        if not selected and not conflict:
            return
        result.append(Hypothesis(
            id=category, category=category, supporting=[row.reference() for row in selected.values()],
            contradictory=[row.reference() for row in conflict], required=list(REQUIREMENTS[category]),
            missing=missing, related_records=list(dict.fromkeys(row.evidence.record_id for row in selected.values())),
            excerpts=excerpts, status="contradicted" if conflict else (
                "partially_supported" if missing else "supported"
            ),
        ))

    def direct(records, key):
        for row in records:
            if excerpt := sentence(row, TEXT[key]):
                return [(row, excerpt)]
        return []

    def basis(kind):
        for signal in state["risks"]:
            if signal["kind"] != kind:
                continue
            keys = [(ref["evidence_id"], ref["snapshot_hash"]) for ref in signal["basis"]]
            if all(key in index for key in keys):
                return [(index[key], None) for key in keys]
        return []

    include("client_feedback_delay", (basis("feedback_sla_elapsed"), direct(text, "feedback")))
    include("interview_scheduling_delay", (basis("pending_interview"), direct(text, "calendar")))
    include("offer_approval_delay", (basis("offer_review_observed"), direct(text, "offer")))

    changes = direct(messages, "change")
    unresolved = direct(messages, "dispute")
    if changes and not unresolved and current:
        brief = sentence(current[0], TEXT["dispute"], "requirements")
        unresolved = [(current[0], brief)] if brief else []
    change_evidence = list(dict.fromkeys(excerpt.text for _, excerpt in [*changes, *unresolved]))
    if len(change_evidence) > 1 or (changes and unresolved and changes == unresolved):
        include("requirements_conflict", ([(row, None) for row in current], [*changes, *unresolved]))
    elif changes:
        include("requirements_conflict", ([(row, None) for row in current], []))

    tasks = [
        row for row in groups["tasks"]
        if row.evidence.content.get("status") == "open" and _overdue(row, reference)
    ]
    commitment = []
    temporal = trace_commitments(messages, reference)
    messages_by_ref = {(row.evidence.evidence_id, row.snapshot_hash): row for row in messages}
    for item in temporal:
        if item.outcome != "explicitly_missed" or item.noncompletion_evidence is None:
            continue
        promise_ref = item.source_evidence[0]
        reply_ref = item.noncompletion_evidence
        promise = messages_by_ref[(promise_ref.evidence_id, promise_ref.snapshot_hash)]
        reply = messages_by_ref[(reply_ref.evidence_id, reply_ref.snapshot_hash)]
        task = next((row for row in tasks if words(item.promised_action) & words(value(row, "title"))), None)
        # An internal task is useful corroboration but its due date never defines the external promise.
        if task is not None:
            commitment = [[(task, None)], [(promise, sentence(promise, PROMISE.pattern))],
                          [(reply, sentence(reply, NONRECEIPT.pattern))]]
            break
    if tasks:
        include("missed_recruiter_commitment", commitment or (
            [(tasks[0], None)], [], [],
        ))

    candidate = direct([row for row in messages if value(row, "state") == "received"
                        and value(row, "sender").endswith("@candidate.invalid")], "candidate")
    if candidate and not (commitment and candidate[0][0] == commitment[2][0][0]):
        reply_ref = candidate[0][0].reference()
        matched = next((item for item in temporal if item.outcome == "explicitly_missed"
                        and item.noncompletion_evidence == reply_ref), None)
        companions = []
        if matched:
            ref = matched.source_evidence[0]
            promise = messages_by_ref[(ref.evidence_id, ref.snapshot_hash)]
            companions.append((promise, sentence(promise, PROMISE.pattern)))
        include("candidate_followup_delay", ([*candidate, *companions],))
    return result


def _overdue(row, reference):
    try:
        due = datetime.fromisoformat(value(row, "due_at"))
    except ValueError:
        return False
    return due.utcoffset() is not None and due < reference
