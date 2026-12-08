import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter

from backend.app.services.fixtures import REFERENCE_TIME


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


@dataclass(frozen=True)
class FixedClock:
    reference: datetime

    def now(self) -> datetime:
        return TypeAdapter(AwareDatetime).validate_python(self.reference).astimezone(UTC)


def evaluation_clock(override: datetime | None = None) -> Clock:
    if override is not None:
        return FixedClock(override)
    configured = os.getenv("UNSTALL_AGENT_CLOCK", "fixture")
    if configured == "system":
        return SystemClock()
    if configured != "fixture":
        raise ValueError("Unsupported investigation clock")
    reference = os.getenv("UNSTALL_FIXTURE_REFERENCE")
    return FixedClock(datetime.fromisoformat(reference) if reference else REFERENCE_TIME)


class AgentSettings(BaseModel):
    model: str = "gpt-5.4-mini"
    max_tool_calls: int = Field(default=16, ge=0, le=50)
    max_iterations: int = Field(default=8, ge=1, le=20)
    max_runtime_seconds: float = Field(default=120, gt=0, le=300)
    max_input_tokens: int = Field(default=100_000, ge=1, le=1_000_000)
    max_output_tokens: int = Field(default=6_000, ge=1, le=30_000)
    max_cost_usd: float = Field(default=0.10, gt=0, le=10)
    max_repair_attempts: int = Field(default=2, ge=0, le=2)
    input_usd_per_million: float | None = Field(default=None, gt=0)
    output_usd_per_million: float | None = Field(default=None, gt=0)

    @property
    def rates(self) -> tuple[float, float] | None:
        if self.input_usd_per_million is not None and self.output_usd_per_million is not None:
            return self.input_usd_per_million, self.output_usd_per_million
        if self.input_usd_per_million is not None or self.output_usd_per_million is not None:
            return None
        if self.model in {"gpt-5.4-mini", "gpt-5.4-mini-2026-03-17"}:
            return 0.75, 4.50
        return None

    def cost(self, input_tokens: int, output_tokens: int) -> float | None:
        if self.rates is None:
            return None
        return (input_tokens * self.rates[0] + output_tokens * self.rates[1]) / 1_000_000


def settings_from_environment() -> AgentSettings:
    return AgentSettings.model_validate({
        field: os.environ[f"UNSTALL_AGENT_{field.upper()}"]
        for field in AgentSettings.model_fields if os.getenv(f"UNSTALL_AGENT_{field.upper()}")
    })
