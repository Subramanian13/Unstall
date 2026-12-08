import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from pydantic import Field

from backend.app.schemas.investigation import Structured
from backend.app.schemas.recovery import ActionType, FindingEligibility, PolicyDecision, PolicyOutcome

EXTERNAL = frozenset({"PREPARE_EMAIL_DRAFT", "SEND_CLIENT_EMAIL", "SEND_CANDIDATE_EMAIL"})
RANK = {"allowed": 0, "approval_required": 1, "requires_review": 2, "denied": 3}
EMAIL = re.compile(r"(?i)^[a-z0-9._%+-]+@[a-z0-9.-]+\.invalid$")
CONFIG = Path(__file__).with_name("sandbox_policy.json")


class RuleSet(Structured):
    decisions: dict[ActionType, PolicyOutcome]
    plan_hours: int = Field(ge=1, le=72)
    action_hours: int = Field(ge=1, le=72)
    verification_hours: int = Field(ge=1, le=168)


class PolicyConfig(Structured):
    version: str
    rules: dict[str, RuleSet]
    agencies: dict[str, str]
    client_rules: dict[str, str]
    clients: dict[str, list[str]]


def config() -> PolicyConfig:
    return PolicyConfig.model_validate_json(CONFIG.read_bytes())


def canonical_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def words(text):
    return set(re.findall(r"[a-z0-9]+", text.lower())) - {"a", "the", "on", "for", "to", "with", "open"}


def duplicates(action_type, title, tasks, fingerprint, active_fingerprints):
    if fingerprint in active_fingerprints:
        return "exact_duplicate_active_action"
    if action_type != "CREATE_INTERNAL_TASK" or not title:
        return None
    terms = words(title)
    for task in tasks:
        if task["status"] != "open":
            continue
        existing = words(task["title"])
        if existing == terms:
            return "exact_duplicate_open_task"
        if terms & existing and len(terms & existing) / len(terms | existing) >= .45:
            return "similar_open_task_requires_review"
    return None


def rules_for(tenant, company, settings):
    agency_name = settings.agencies.get(tenant)
    client_name = settings.client_rules.get(company, "standard") if company in settings.clients.get(tenant, []) else None
    return settings.rules.get(agency_name), settings.rules.get(client_name), agency_name, client_name


def decide(*, settings, tenant, company, action_type, actor_can_plan, eligibility: FindingEligibility,
           current, target_valid, duplicate, due_at: datetime, now: datetime, dependencies_valid=True):
    agency, client, agency_name, client_name = rules_for(tenant, company, settings)
    reasons = []
    outcomes: list[PolicyOutcome] = []

    def check(outcome, reason):
        outcomes.append(outcome)
        reasons.append(reason)

    if not actor_can_plan or not dependencies_valid or due_at <= now:
        check("denied", "actor_dependency_or_expiry_invalid")
    if not target_valid:
        check("denied", "target_not_authorized")
    if (eligibility.outcome != "actionable" or not current) and action_type != "REQUEST_HUMAN_REVIEW":
        check("denied", "finding_or_current_context_ineligible")
    if eligibility.outcome in {"not_actionable", "requires_reinvestigation"} and action_type == "REQUEST_HUMAN_REVIEW":
        check("denied", "human_review_not_eligible")
    if duplicate:
        check("requires_review" if duplicate == "similar_open_task_requires_review" else "denied", duplicate)
    for source, rule in (("agency", agency), ("client", client)):
        if rule is None or action_type not in rule.decisions:
            check("requires_review", f"{source}_structured_policy_missing")
        else:
            check(rule.decisions[action_type], f"{source}_structured_policy")
    if action_type in EXTERNAL:
        check("approval_required", "explicit_human_approval_for_communication")
    return PolicyDecision(
        policy_version=f"{settings.version}:{canonical_hash(settings.model_dump(mode='json'))[:16]}",
        action_type=action_type, finding_id=eligibility.finding_id, outcome=max(outcomes, key=RANK.get), reasons=reasons,
        policy_refs=[f"agency:{tenant}:{agency_name or 'missing'}", f"client:{company}:{client_name or 'missing'}"],
        evaluated_at=now,
    )
