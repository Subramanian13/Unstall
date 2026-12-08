import json
import os
from dataclasses import dataclass
from typing import Protocol

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langsmith import tracing_context
from openai import APIConnectionError, APIStatusError, RateLimitError

from backend.app.agent.config import AgentSettings
from backend.app.agent.prompts import PLAN, SYNTHESIZE, SYSTEM
from backend.app.agent.state import ToolSelection
from backend.app.schemas.investigation import DraftFindings


@dataclass
class ModelReply:
    calls: list[ToolSelection] | None = None
    draft: DraftFindings | None = None
    usage: tuple[int, int] | None = None
    outcome: str = "ok"


class ModelUnavailable(RuntimeError):
    def __init__(self, reason: str, transient: bool = False):
        self.reason = reason
        self.transient = transient
        super().__init__(reason)


class InvestigationModel(Protocol):
    async def respond(self, phase: str, payload: dict, tools: list[dict], max_output: int) -> ModelReply: ...


class OpenAIInvestigator:
    def __init__(self, settings: AgentSettings):
        if not os.getenv("OPENAI_API_KEY"):
            raise ModelUnavailable("openai_key_missing")
        if settings.rates is None:
            raise ModelUnavailable("model_pricing_unavailable")
        self.chat = ChatOpenAI(
            model=settings.model, max_retries=0, timeout=25,
            base_url="https://api.openai.com/v1", use_responses_api=False,
        )

    async def respond(self, phase: str, payload: dict, tools: list[dict], max_output: int) -> ModelReply:
        messages = [
            SystemMessage(content=SYSTEM),
            HumanMessage(content=(PLAN if phase == "plan" else SYNTHESIZE) + "\n" + json.dumps(payload)),
        ]
        try:
            with tracing_context(enabled=False):
                if phase == "plan":
                    response = await self.chat.bind_tools(tools, max_tokens=max_output).ainvoke(messages)
                    usage = _usage(response)
                    if response.additional_kwargs.get("refusal") or response.response_metadata.get("finish_reason") == "content_filter":
                        return ModelReply(usage=usage, outcome="model_refusal")
                    if response.invalid_tool_calls or response.response_metadata.get("finish_reason") == "length":
                        return ModelReply(usage=usage, outcome="invalid_tool_selection")
                    return ModelReply(calls=[
                        {"name": item["name"], "args": item["args"]} for item in response.tool_calls[:3]
                    ], usage=usage)

                response = await self.chat.with_structured_output(
                    DraftFindings, method="json_schema", include_raw=True, strict=False, max_tokens=max_output,
                ).ainvoke(messages)
                raw = response["raw"]
                if raw.additional_kwargs.get("refusal") or raw.response_metadata.get("finish_reason") == "content_filter":
                    return ModelReply(usage=_usage(raw), outcome="model_refusal")
                return ModelReply(draft=response["parsed"], usage=_usage(raw),
                                  outcome="invalid_structured_output" if response["parsed"] is None else "ok")
        except RateLimitError:
            raise ModelUnavailable("model_rate_limited", transient=True) from None
        except APIConnectionError:
            raise ModelUnavailable("model_connection_failure", transient=True) from None
        except APIStatusError as error:
            raise ModelUnavailable("model_api_failure", transient=error.status_code >= 500) from None
        except Exception:
            raise ModelUnavailable("model_request_failed") from None


def _usage(response) -> tuple[int, int] | None:
    data = response.usage_metadata
    return (data["input_tokens"], data["output_tokens"]) if data else None
