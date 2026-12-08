from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')


class NewConversation(Contract):
    id: UUID


class Submit(Contract):
    request_id: UUID
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class JobLookup(Contract):
    query: str = Field(default='', max_length=140)
    view: Literal['all', 'attention', 'feedback', 'commitments', 'unresolved'] = 'all'


class Target(Contract):
    job_id: UUID


class InboxQuery(Contract):
    view: Literal['approvals', 'followups', 'resolved_week']


class WorkflowRequest(Target):
    operation: Literal['investigate', 'plan', 'recover']


class JobCard(Target):
    kind: Literal['job'] = 'job'
    title: str
    client: str
    health: str
    issues: list[str]
    investigation_id: UUID | None = None
    plan_id: UUID | None = None


class EvidenceRecord(Contract):
    source: str
    recorded_at: datetime
    excerpt: str | None = None


class ReviewCard(Target):
    kind: Literal['review'] = 'review'
    investigation_id: UUID
    title: str
    status: str
    explanation: list[str]
    questions: list[str]
    records: list[EvidenceRecord]


class ApprovalCard(Target):
    kind: Literal['approval'] = 'approval'
    approval_id: UUID
    title: str
    client: str


class ExecutionCard(Target):
    kind: Literal['execution'] = 'execution'
    execution_id: UUID
    title: str
    status: str
    actions: list[str]
    next_check: datetime | None = None
    followup_pending: bool = False


class Recommendation(Target):
    kind: Literal['recommendation'] = 'recommendation'
    plan_id: UUID
    title: str
    actions: list[str]


class Proposal(WorkflowRequest):
    kind: Literal['proposal'] = 'proposal'
    title: str


class Outcome(ExecutionCard):
    kind: Literal['outcome'] = 'outcome'
    summary: str
    observed_at: datetime
    verification_outcome: str


Attachment = Annotated[JobCard | ReviewCard | ApprovalCard | ExecutionCard | Recommendation | Proposal | Outcome,
                       Field(discriminator='kind')]


class Answer(Contract):
    text: str
    attachments: list[Attachment] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    unreviewed_open_jobs: int = 0
    review_explained: bool = False


class ConversationView(Contract):
    id: UUID
    title: str
    updated_at: datetime


class TurnView(Contract):
    id: UUID
    message: str
    status: str
    progress: str | None
    confirms_turn_id: UUID | None = None
    answer: Answer | None
    preview: str | None = None
    created_at: datetime
    completed_at: datetime | None


class NoticeView(Contract):
    id: UUID
    created_at: datetime
    answer: Answer


class ChatView(Contract):
    conversation: ConversationView
    turns: list[TurnView]
    notices: list[NoticeView]
    older_than: datetime | None = None


class Usage(Contract):
    provenance: Literal['live', 'scripted', 'confirmed_workflow']
    model_calls: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0
    metering_complete: bool = True
    elapsed_ms: int = 0
    error: str | None = None


class Worklist(Contract):
    appointments: list[ExecutionCard] = Field(default_factory=list)
    approvals: list[ApprovalCard] = Field(default_factory=list)
    recent_outcomes: list[ExecutionCard] = Field(default_factory=list)
    conversation_links: dict[UUID, UUID] = Field(default_factory=dict)
    approval_links: dict[UUID, UUID] = Field(default_factory=dict)


class ReviewPoint(Contract):
    issue: str
    basis: str
    impact: str
    next_step: str
    observation: EvidenceRecord | None = None


class ReviewContext(Contract):
    title: str
    client: str
    status: str
    reviewed_at: datetime | None
    points: list[ReviewPoint]
    questions: list[str]
    next_step: str | None = None
    suggested_question: str | None = None


class ToolResult(Contract):
    text: str
    attachments: list[Attachment] = Field(default_factory=list)
    unreviewed_open_jobs: int = 0
    review_context: ReviewContext | None = None
