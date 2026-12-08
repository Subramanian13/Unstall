from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from backend.app.schemas.evidence import Evidence

SupportedCategory = Literal[
    "client_feedback_delay", "candidate_followup_delay", "interview_scheduling_delay",
    "offer_approval_delay", "requirements_conflict", "missed_recruiter_commitment",
]
Category = Literal[SupportedCategory, "other_operational_blocker"]
Health = Literal["healthy", "blocked", "paused", "uncertain"]
WorkflowStatus = Literal["running", "completed", "partial", "recoverable_failure", "failed"]
Advice = Literal["verify_owner", "clarify_timeline", "reconcile_records", "confirm_pause_review"]


class Structured(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceReference(Structured):
    evidence_id: str = Field(min_length=1, max_length=160)
    snapshot_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


CommitmentStatus = Literal["made", "not_yet_due", "overdue_completion_unknown", "explicitly_missed",
                 "completed", "cancelled_or_superseded", "insufficient_evidence"]


class Commitment(Structured):
    id: UUID
    responsible_actor: str | None
    intended_recipient: str | None
    promised_action: str
    created_at: AwareDatetime
    promised_deadline: AwareDatetime | None
    observation_at: AwareDatetime | None = None
    outcome: CommitmentStatus
    completion_evidence: EvidenceReference | None = None
    noncompletion_evidence: EvidenceReference | None = None
    source_evidence: list[EvidenceReference]
    ambiguity: list[str] = Field(default_factory=list)


class EvidenceExcerpt(Structured):
    reference: EvidenceReference
    field: Literal["body", "requirements"]
    text: str = Field(min_length=1, max_length=600)


class Hypothesis(Structured):
    id: str
    category: SupportedCategory
    supporting: list[EvidenceReference] = Field(default_factory=list)
    contradictory: list[EvidenceReference] = Field(default_factory=list)
    required: list[str]
    missing: list[str]
    related_records: list[UUID] = Field(default_factory=list)
    excerpts: list[EvidenceExcerpt] = Field(default_factory=list)
    status: Literal["unverified", "partially_supported", "supported", "contradicted", "insufficient_evidence"]


class EvidenceSnapshot(Structured):
    evidence: Evidence
    snapshot_hash: str
    retrieved_at: AwareDatetime
    tool: str
    call_id: UUID

    def reference(self) -> EvidenceReference:
        return EvidenceReference(evidence_id=self.evidence.evidence_id, snapshot_hash=self.snapshot_hash)


class MissingInformation(Structured):
    question: str = Field(min_length=1, max_length=200)


class Contradiction(Structured):
    summary: str = Field(min_length=1, max_length=240)
    evidence: list[EvidenceReference] = Field(min_length=2, max_length=6)


class PreliminaryRecommendation(Structured):
    suggestion: Advice


class Finding(Structured):
    category: Category
    summary: str = Field(min_length=1, max_length=180)
    explanation: str = Field(min_length=1, max_length=500)
    severity: Literal["low", "medium", "high", "critical"]
    confidence: Literal["low", "medium", "high"]
    evidence: list[EvidenceReference] = Field(min_length=1, max_length=10)
    timestamps: list[AwareDatetime] = Field(min_length=1, max_length=10)
    affected_records: list[UUID] = Field(min_length=1, max_length=10)
    excerpts: list[EvidenceExcerpt] = Field(default_factory=list, max_length=10)
    relationship: Literal["primary", "independent", "secondary", "downstream"] | None = None
    missing_information: list[MissingInformation] = Field(default_factory=list, max_length=5)
    contradictions: list[Contradiction] = Field(default_factory=list, max_length=5)


class ProposedFinding(Structured):
    category: SupportedCategory
    evidence: list[EvidenceReference] = Field(min_length=1, max_length=10)
    severity: Literal["low", "medium", "high", "critical"]
    confidence: Literal["low", "medium", "high"]


class ProposedContradiction(Structured):
    evidence: list[EvidenceReference] = Field(min_length=2, max_length=6)


class DraftFindings(Structured):
    health: Health
    findings: list[ProposedFinding] = Field(max_length=8)
    contradictions: list[ProposedContradiction] = Field(max_length=5)
    missing_information: list[MissingInformation] = Field(max_length=5)
    recommendations: list[PreliminaryRecommendation] = Field(max_length=4)


class RiskSignal(Structured):
    kind: str
    observed: str
    basis: list[EvidenceReference]


class InvestigationMetrics(Structured):
    initial_tool_calls: int = 0
    discovery_calls: int = 0
    tool_calls: int = 0
    iterations: int = 0
    repairs: int = 0
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    usage_complete: bool = True
    estimated_cost_usd: float | None = None
    duration_ms: int = 0


class InvestigationResult(Structured):
    id: UUID
    job_id: UUID
    reference_time: AwareDatetime
    status: WorkflowStatus
    health: Health
    termination_reason: str
    risks: list[RiskSignal]
    commitments: list[Commitment] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    findings: list[Finding]
    contradictions: list[Contradiction]
    missing_information: list[MissingInformation]
    recommendations: list[PreliminaryRecommendation]
    validation_errors: list[str]
    metrics: InvestigationMetrics


class InvestigationCreate(Structured):
    job_id: UUID
    reference_time: AwareDatetime | None = None
