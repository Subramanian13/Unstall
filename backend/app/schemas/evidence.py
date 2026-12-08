from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, StringConstraints

Source = Literal["recruitment", "communication", "calendar", "knowledge"]
Status = Literal["ok", "not_found", "forbidden", "conflict", "approval_required", "invalid_input"]
Limit = Annotated[int, Field(ge=1, le=50)]
Offset = Annotated[int, Field(ge=0, le=10_000)]
Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Key = Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")]
SandboxEmail = Annotated[
    str, StringConstraints(max_length=254, pattern=r"^[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+\.invalid$")
]


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=1, max_length=160)
    source_system: Source
    record_id: UUID
    timestamp: AwareDatetime
    content: dict[str, JsonValue]


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Status = "ok"
    records: list[Evidence] = Field(default_factory=list, max_length=50)
    next_offset: Offset | None = None
    detail: str | None = Field(default=None, max_length=200)
    replayed: bool = False
