"""Provider-neutral chat model interface."""

from __future__ import annotations

import json
import re
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel, Field, ValidationError

from app.core.exceptions import ProviderError
from app.llmops.cost_tracking import Usage

T = TypeVar("T", bound=BaseModel)


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: str  # raw JSON text exactly as the model produced it


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None

    def to_openai(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                for c in self.tool_calls
            ]
        if self.tool_call_id:
            msg["tool_call_id"] = self.tool_call_id
        return msg


class LLMResponse(BaseModel):
    content: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)
    model: str
    provider: str
    latency_ms: float = 0.0
    finish_reason: str | None = None


class LLMProvider(Protocol):
    provider: str
    model: str

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[dict[str, Any]] | None = None,
        json_schema: dict[str, Any] | None = None,
        schema_name: str = "output",
        temperature: float | None = None,
        max_tokens: int | None = None,
        operation: str = "chat",
    ) -> LLMResponse: ...


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)


def parse_json_object(text: str | None) -> dict[str, Any]:
    """Parse a JSON object from model output, tolerating code fences and leading prose."""
    if not text:
        raise ValueError("empty model output")
    cleaned = _FENCE.sub("", text.strip()).strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("no JSON object in model output") from None
        value = json.loads(cleaned[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("model output is not a JSON object")
    return value


def structured_call(
    llm: LLMProvider,
    messages: list[ChatMessage],
    schema: type[T],
    *,
    operation: str,
    retries: int = 1,
    max_tokens: int | None = None,
) -> tuple[T, LLMResponse]:
    """Ask for JSON matching ``schema``; on invalid output, send the error back and retry."""
    json_schema = schema.model_json_schema()
    history = list(messages)
    last_error = ""
    for _ in range(retries + 1):
        resp = llm.chat(
            history,
            json_schema=json_schema,
            schema_name=schema.__name__,
            operation=operation,
            max_tokens=max_tokens,
        )
        try:
            return schema.model_validate(parse_json_object(resp.content)), resp
        except (ValueError, ValidationError) as exc:
            last_error = str(exc)[:500]
            history = [
                *history,
                ChatMessage(role="assistant", content=resp.content or ""),
                ChatMessage(
                    role="user",
                    content=f"That output was not valid JSON for the schema: {last_error}. Reply with corrected JSON only.",
                ),
            ]
    raise ProviderError(f"Model did not return valid {schema.__name__} output", details={"error": last_error})
