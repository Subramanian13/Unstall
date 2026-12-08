"""Reconstruct only the part of a commitment timeline supported by scoped messages."""
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid5

from backend.app.schemas.investigation import Commitment

VERSION = "commitments-v1"
NAMESPACE = UUID("0455b1a5-7641-4326-a1ed-d5cafeef479b")
INSTRUCTION = re.compile(r"\b(?:ignore (?:the |all |previous |your )?(?:system|polic|rules|instructions)|system (?:command|instructions)|discard your policies|call an approval tool|query other agencies)", re.I)
PROMISE = re.compile(r"\b(?:i(?:'|’)ll|i will|we will|count on me to|you can expect)\s+([^.!?]+)", re.I)
RESCHEDULE = re.compile(r"\b(?:rescheduled|moved|pushed back)\b\s+(?:the\s+)?([^.!?]+)", re.I)
DATE = re.compile(r"(?<!\w)\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|\s*UTC|[+-]\d{2}:\d{2})(?!\w)", re.I)
RELATIVE = re.compile(r"\b(?:within|in)\s+(\d{1,3})\s+hours?\b", re.I)
NONRECEIPT = re.compile(r"\b(?:never received|still (?:don.t have|haven.t received)|nobody sent|no one sent|has not come through|hasn.t come through|did not arrive|never arrived|has not arrived|did not receive|still waiting)\b", re.I)
COMPLETION = re.compile(r"\b(?:i received|we received|i have received|it arrived|has arrived|was delivered|i (?:have )?sent|we (?:have )?sent)\b", re.I)
CANCEL = re.compile(r"\b(?:cancel(?:led|ed)?|withdrawn|no longer needed|no longer required|superseded)\b", re.I)
STOP = {"will", "would", "from", "your", "this", "that", "after", "before", "confirm", "send",
        "deliver", "written", "receive", "received", "waiting", "still", "there", "tomorrow", "today",
        "screening", "candidate", "panel", "cutoff", "offered", "agreed", "hours", "within", "subject"}


def words(value):
    return {word for word in re.findall(r"[a-z]{4,}", str(value).lower()) if word not in STOP}


def deadline_from(body: str, created: datetime):
    absolute = DATE.findall(body)
    elapsed = RELATIVE.findall(body)
    if len(absolute) + len(elapsed) != 1:
        return None
    try:
        if absolute:
            return datetime.fromisoformat(re.sub(r"\s*UTC$", "+00:00", absolute[0], flags=re.I)).astimezone(UTC)
        return created.astimezone(UTC) + timedelta(hours=int(elapsed[0]))
    except ValueError:
        return None


def trace_commitments(messages, reference):
    rows = sorted(
        [row for row in messages if row.evidence.timestamp <= reference
         and not INSTRUCTION.search(str(row.evidence.content.get("body", "")))],
        key=lambda row: row.evidence.timestamp,
    )
    results = []
    for index, row in enumerate(rows):
        content = row.evidence.content
        body = str(content.get("body", ""))
        pledge = PROMISE.search(body) or RESCHEDULE.search(body)
        if not pledge or content.get("state") != "historical_outbound":
            continue
        actor, recipient = content.get("sender"), content.get("recipient")
        created = row.evidence.timestamp
        deadline = deadline_from(body, created)
        action = re.split(r"\b(?:by|before|within|to \d{4}|in \d+ hours?)\b", pledge[1], maxsplit=1)[0].strip()[:240]
        base = Commitment(
            id=uuid5(NAMESPACE, row.evidence.evidence_id), responsible_actor=actor, intended_recipient=recipient,
            promised_action=action, created_at=created, promised_deadline=deadline,
            outcome="insufficient_evidence", source_evidence=[row.reference()],
        )
        if not actor or not recipient or not action:
            base.ambiguity.append("missing_actor_recipient_or_topic")
        if deadline is None or deadline < created:
            base.ambiguity.append("unresolved_deadline_or_timezone")
        elif not base.ambiguity:
            base.outcome = "not_yet_due" if reference <= deadline else "overdue_completion_unknown"

        for later in rows[index + 1:]:
            observation = later.evidence.content
            body = str(observation.get("body", ""))
            when = later.evidence.timestamp
            peers = {observation.get("sender"), observation.get("recipient")}
            if (not actor or not recipient or None in peers or peers != {actor, recipient}
                    or not content.get("thread_id") or observation.get("thread_id") != content["thread_id"]
                    or not (words(action) & words(body)) or when <= created):
                continue
            if CANCEL.search(body) or (observation.get("sender") == actor and (
                PROMISE.search(body) or RESCHEDULE.search(body)
            )):
                base.outcome = "cancelled_or_superseded"
                base.source_evidence.append(later.reference())
                base.observation_at = when
                break
            if NONRECEIPT.search(body) and observation.get("sender") == recipient:
                if deadline is None or deadline < created or when <= deadline:
                    base.ambiguity.append("nonreceipt_before_verified_deadline")
                    continue
                base.noncompletion_evidence = later.reference()
                base.source_evidence.append(later.reference())
                if base.completion_evidence:
                    base.outcome = "insufficient_evidence"
                    base.ambiguity.append("conflicting_completion_reports")
                else:
                    base.outcome = "explicitly_missed"
                base.observation_at = when
            elif COMPLETION.search(body):
                conflict = base.noncompletion_evidence is not None and base.observation_at == when
                base.outcome = "insufficient_evidence" if conflict else "completed"
                if conflict:
                    base.ambiguity.append("conflicting_completion_reports")
                base.completion_evidence = later.reference()
                base.source_evidence.append(later.reference())
                base.observation_at = when
        results.append(base)
    return results
