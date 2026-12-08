from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from backend.app.schemas.investigation import EvidenceReference, EvidenceSnapshot, Structured

ActionType = Literal["CREATE_INTERNAL_TASK", "CREATE_INTERNAL_NOTE", "PREPARE_EMAIL_DRAFT",
                     "SEND_CLIENT_EMAIL", "SEND_CANDIDATE_EMAIL", "SCHEDULE_VERIFICATION", "REQUEST_HUMAN_REVIEW"]
Eligibility = Literal["actionable", "requires_human_review", "requires_reinvestigation", "not_actionable"]
PolicyOutcome = Literal["allowed", "approval_required", "denied", "requires_review"]
PlanStatus = Literal["draft", "validation_failed", "awaiting_approval", "partially_approved",
                     "ready_for_execution", "rejected", "expired", "superseded", "cancelled"]
ApprovalStatus = Literal["pending", "approved", "rejected", "expired", "revoked", "superseded", "consumed"]
Audience = Literal["client", "candidate"]


class FindingEligibility(Structured):
    finding_id: UUID
    category: str
    outcome: Eligibility
    reasons: list[str]
    evidence: list[EvidenceReference]


class RecoveryObjective(Structured):
    description: str
    expected_operational_outcome: str


class ActionDependency(Structured):
    action_id: UUID


class ActionPrecondition(Structured):
    kind: Literal["active_job", "finding_still_actionable", "target_still_authorized", "no_duplicate_intervention",
                  "approval_is_current"]
    satisfied_as_of: AwareDatetime | None


class ActionSuccessCriterion(Structured):
    action_completion: str
    operational_outcome: str
    business_impact: Literal["unmeasured"] = "unmeasured"


class ApprovalRequirement(Structured):
    required: bool
    permission: Literal["approve"] = "approve"
    reasons: list[str]


class PolicyDecision(Structured):
    policy_version: str
    action_type: ActionType
    finding_id: UUID
    outcome: PolicyOutcome
    reasons: list[str]
    policy_refs: list[str]
    evaluated_at: AwareDatetime


class RecoveryVerificationPlan(Structured):
    finding_id: UUID
    source: Literal["get_pipeline", "get_tasks", "list_interviews", "search_emails", "get_job"]
    required_observation: str
    reference_time: AwareDatetime
    deadline: AwareDatetime
    max_attempts: Literal[2] = 2
    retry_interval_hours: Literal[12] = 12
    escalation_condition: str


class TaskPayload(Structured):
    kind: Literal["task"] = "task"
    assignee_id: UUID
    title: str


class NotePayload(Structured):
    kind: Literal["note"] = "note"
    body: str


class EmailPayload(Structured):
    kind: Literal["email"] = "email"
    audience: Audience
    recipient_record_id: UUID
    recipient: str
    subject: str
    body: str


class VerificationPayload(Structured):
    kind: Literal["verification"] = "verification"
    condition: RecoveryVerificationPlan


class ReviewPayload(Structured):
    kind: Literal["review"] = "review"
    question: str


ActionPayload = Annotated[
    TaskPayload | NotePayload | EmailPayload | VerificationPayload | ReviewPayload, Field(discriminator="kind"),
]


class RecoveryAction(Structured):
    id: UUID
    action_type: ActionType
    responsible_actor_id: UUID
    intended_target_id: UUID
    payload: ActionPayload
    finding_ids: list[UUID]
    evidence: list[EvidenceReference]
    preconditions: list[ActionPrecondition]
    dependencies: list[ActionDependency]
    due_at: AwareDatetime
    approval: ApprovalRequirement
    policy: PolicyDecision
    payload_hash: str
    fingerprint: str
    idempotency_key: UUID
    success: ActionSuccessCriterion
    failure_handling: str


class RecoveryPlan(Structured):
    id: UUID
    version_id: UUID
    tenant_id: UUID
    job_id: UUID
    investigation_id: UUID
    version: int
    status: PlanStatus
    priority: Literal["normal", "high"]
    objective: RecoveryObjective
    eligibility: list[FindingEligibility]
    evidence: list[EvidenceReference]
    current_observations: list[EvidenceSnapshot] = Field(default_factory=list)
    actions: list[RecoveryAction]
    decisions: list[PolicyDecision]
    verification: list[RecoveryVerificationPlan]
    expires_at: AwareDatetime
    trace: list[dict]
    model: str | None
    prompt_version: str
    workflow_version: str


class ActionProposal(Structured):
    action_type: ActionType
    finding_id: UUID
    target_id: UUID | None = None
    audience: Audience | None = None
    depends_on: list[int] = Field(default_factory=list, max_length=5)


class PlanProposal(Structured):
    actions: list[ActionProposal] = Field(max_length=6)


class PlanRequest(Structured):
    investigation_id: UUID


class PlanRevision(Structured):
    expected_version: int = Field(ge=1)
    proposal: PlanProposal | None = None


class ApprovalCommand(Structured):
    expected_payload_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class ApprovalResult(Structured):
    id: UUID
    plan_id: UUID
    version_id: UUID
    plan_version: int
    action_id: UUID
    action_type: ActionType
    payload_hash: str
    intended_recipient: str | None
    requesting_actor: str
    deciding_actor: str | None
    decided_at: AwareDatetime | None
    expires_at: AwareDatetime
    status: ApprovalStatus
