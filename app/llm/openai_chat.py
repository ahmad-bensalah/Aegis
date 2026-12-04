"""Chat provider for any OpenAI-compatible endpoint: Ollama, vLLM, OpenAI, Azure OpenAI.

The ``openai`` SDK client is injected, so the same class serves:

* Ollama / OpenAI-compatible: ``OpenAI(base_url=..., api_key=...)``
* Azure OpenAI: ``AzureOpenAI(azure_endpoint=..., api_version=..., api_key | azure_ad_token_provider)``
  with ``model`` set to the *deployment* name.
"""

from __future__ import annotations

import time
from typing import Any

import openai

from app.core.exceptions import ProviderError
from app.core.logging import get_logger, request_id_var
from app.llm.base import ChatMessage, LLMResponse, ToolCall
from app.llmops.cost_tracking import LedgerRow, Usage, estimate_cost, ledger
from app.llmops.latency import latency
from app.llmops.tracing import span

log = get_logger("aegis.llm")


_CONSTRAINT_KEYS = {
    "title",
    "default",
    "maxLength",
    "minLength",
    "maxItems",
    "minItems",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "pattern",
    "format",
}


def simplify_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Inline $refs and drop constraint keywords before sending a schema to the server.

    Constrained-decoding engines (Ollama in particular) can crash on $ref/$defs or on length
    and range constraints. The full schema is still enforced: every response is validated
    with the Pydantic model after it comes back (see ``structured_call``).
    """
    defs = schema.get("$defs", {})

    def walk(node: Any, *, names: bool = False) -> Any:
        if isinstance(node, dict):
            if names:  # keys of "properties" are field names, not keywords: keep them all
                return {k: walk(v) for k, v in node.items()}
            if "$ref" in node:
                return walk(defs.get(node["$ref"].split("/")[-1], {}))
            return {
                k: walk(v, names=k == "properties")
                for k, v in node.items()
                if k not in _CONSTRAINT_KEYS and k != "$defs"
            }
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    result: dict[str, Any] = walk(schema)
    return result


def _usage(raw: Any) -> Usage:
    if raw is None:
        return Usage()
    cached = 0
    details = getattr(raw, "prompt_tokens_details", None)
    if details is not None:
        cached = getattr(details, "cached_tokens", 0) or 0
    return Usage(
        input_tokens=getattr(raw, "prompt_tokens", 0) or 0,
        cached_input_tokens=cached,
        output_tokens=getattr(raw, "completion_tokens", 0) or 0,
    )


class OpenAIChatProvider:
    def __init__(
        self,
        client: openai.OpenAI,
        model: str,
        provider: str,
        *,
        temperature: float = 0.0,
        max_tokens: int = 800,
        reasoning_effort: str | None = None,
    ):
        self.client = client
        self.model = model
        self.provider = provider
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.reasoning_effort = reasoning_effort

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
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": [m.to_openai() for m in messages],
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.max_tokens,
        }
        if self.reasoning_effort:
            kwargs["reasoning_effort"] = self.reasoning_effort
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if json_schema is not None:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": simplify_schema(json_schema), "strict": False},
            }

        start = time.perf_counter()
        with span(
            "llm.chat", **{"llm.provider": self.provider, "llm.model": self.model, "llm.operation": operation}
        ) as s:
            try:
                resp = self._create(kwargs, json_schema)
            except openai.APIError as exc:
                elapsed = (time.perf_counter() - start) * 1000
                self._record(operation, Usage(), elapsed, ok=False)
                log.warning(
                    "llm_error", provider=self.provider, model=self.model, error_type=type(exc).__name__
                )
                raise ProviderError(f"{self.provider} model call failed ({type(exc).__name__})") from exc
            elapsed = (time.perf_counter() - start) * 1000
            choice = resp.choices[0]
            usage = _usage(resp.usage)
            s.set_attribute("llm.input_tokens", usage.input_tokens)
            s.set_attribute("llm.output_tokens", usage.output_tokens)
            s.set_attribute("llm.latency_ms", round(elapsed, 2))

        self._record(operation, usage, elapsed, ok=True)
        tool_calls = [
            ToolCall(id=c.id, name=c.function.name, arguments=c.function.arguments or "{}")
            for c in (choice.message.tool_calls or [])
            if getattr(c, "function", None) is not None
        ]
        return LLMResponse(
            content=choice.message.content,
            tool_calls=tool_calls,
            usage=usage,
            model=self.model,
            provider=self.provider,
            latency_ms=round(elapsed, 2),
            finish_reason=choice.finish_reason,
        )

    def _create(self, kwargs: dict[str, Any], json_schema: dict[str, Any] | None) -> Any:
        try:
            return self.client.chat.completions.create(**kwargs)
        except (openai.BadRequestError, openai.InternalServerError):
            # Some OpenAI-compatible servers accept only {"type": "json_object"}, and some
            # (Ollama's grammar engine) fail with a 500 on schemas they cannot compile.
            if json_schema is None:
                raise
            kwargs = {**kwargs, "response_format": {"type": "json_object"}}
            return self.client.chat.completions.create(**kwargs)

    def _record(self, operation: str, usage: Usage, elapsed_ms: float, *, ok: bool) -> None:
        latency.observe(f"llm.{operation}", elapsed_ms)
        ledger.record(
            LedgerRow(
                operation=operation,
                model=self.model,
                provider=self.provider,
                usage=usage,
                latency_ms=round(elapsed_ms, 2),
                cost_usd=estimate_cost(self.model, self.provider, usage),
                request_id=request_id_var.get(),
                ok=ok,
            )
        )
