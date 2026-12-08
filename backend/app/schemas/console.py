from datetime import datetime
from typing import Any, Generic, TypeVar
from uuid import UUID

from pydantic import BaseModel

from backend.app.schemas.investigation import EvidenceSnapshot, InvestigationMetrics

Record = TypeVar("Record")


class Page(BaseModel, Generic[Record]):
    records: list[Record]
    next_offset: int | None


class InvestigationListItem(BaseModel):
    id: UUID
    job_id: UUID
    status: str
    health: str
    finding_count: int
    reference_time: datetime
    created_at: datetime
    updated_at: datetime
    model: str | None


class InvestigationTrace(Page[dict[str, Any]]):
    model: str
    prompt_version: str | None = None
    graph_version: str | None = None
    validator_version: str | None = None
    model_config_version: str | None = None
    status: str
    metrics: InvestigationMetrics
    termination_reason: str


class PlanListItem(BaseModel):
    id: UUID
    job_id: UUID
    investigation_id: UUID
    version: int
    status: str
    objective: str
    action_count: int
    approval_count: int
    priority: str
    created_at: datetime


class ExecutionSummary(BaseModel):
    id: UUID
    job_id: UUID
    plan_id: UUID
    version_id: UUID
    status: str
    reason: str
    updated_at: datetime
    expires_at: datetime
    cycle: int
    followup: dict[str, Any]
    plan_version: int | None = None
    action_count: int | None = None
    succeeded_actions: int | None = None
    verification_checks: int | None = None


class ActionRun(BaseModel):
    id: UUID
    action_id: UUID
    status: str
    reason: str
    attempts: int
    result: dict[str, Any]
    updated_at: datetime
    dispatched_at: datetime | None
    completed_at: datetime | None


class ExecutionEventView(BaseModel):
    id: UUID
    created_at: datetime
    event: str
    details: dict[str, Any]


class VerificationView(BaseModel):
    id: UUID
    created_at: datetime
    finding_id: UUID
    attempt: int
    outcome: str
    evidence: list[EvidenceSnapshot]


class ScanView(BaseModel):
    scan_id: UUID
    status: str
    result: dict[str, Any] | None = None
