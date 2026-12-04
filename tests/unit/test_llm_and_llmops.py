from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest

from app.core.exceptions import ProviderError
from app.llm.base import ChatMessage, parse_json_object
from app.llm.openai_chat import OpenAIChatProvider
from app.llmops.cost_tracking import CostLedger, Usage, estimate_cost
from app.llmops.latency import LatencyRecorder, percentile
from app.llmops.model_registry import ModelInfo, ModelRegistry


class _FakeCompletions:
    def __init__(self, behaviour: list[Any]):
        self.behaviour = behaviour
        self.kwargs: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.kwargs.append(kwargs)
        item = self.behaviour.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _response(content: str | None = None, tool_calls: list[Any] | None = None) -> Any:
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    usage = SimpleNamespace(
        prompt_tokens=100, completion_tokens=20, prompt_tokens_details=SimpleNamespace(cached_tokens=40)
    )
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=usage)


def _client(behaviour: list[Any]) -> Any:
    return SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions(behaviour)))


def _bad_request() -> openai.BadRequestError:
    req = httpx.Request("POST", "http://x")
    return openai.BadRequestError("bad", response=httpx.Response(400, request=req), body=None)


def test_chat_parses_content_usage_and_tool_calls() -> None:
    call = SimpleNamespace(
        id="c1", function=SimpleNamespace(name="search_documents", arguments='{"query":"x"}')
    )
    client = _client([_response("hi", [call])])
    llm = OpenAIChatProvider(client, "qwen2.5:3b", "ollama")
    resp = llm.chat([ChatMessage(role="user", content="hello")], tools=[{"type": "function"}])
    assert resp.content == "hi" and resp.tool_calls[0].name == "search_documents"
    assert resp.usage == Usage(input_tokens=100, cached_input_tokens=40, output_tokens=20)
    assert client.chat.completions.kwargs[0]["tool_choice"] == "auto"


def test_json_schema_falls_back_to_json_object() -> None:
    client = _client([_bad_request(), _response('{"a": 1}')])
    llm = OpenAIChatProvider(client, "m", "openai_compatible")
    llm.chat([ChatMessage(role="user", content="x")], json_schema={"type": "object"})
    sent = client.chat.completions.kwargs
    assert sent[0]["response_format"]["type"] == "json_schema"
    assert sent[1]["response_format"] == {"type": "json_object"}


def test_api_errors_become_provider_errors() -> None:
    req = httpx.Request("POST", "http://x")
    client = _client([openai.APIConnectionError(request=req)])
    with pytest.raises(ProviderError):
        OpenAIChatProvider(client, "m", "ollama").chat([ChatMessage(role="user", content="x")])


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('```json\n{"a": 2}\n```', {"a": 2}),
        ('Sure! {"a": 3} hope it helps', {"a": 3}),
    ],
)
def test_parse_json_object(text: str, expected: dict[str, Any]) -> None:
    assert parse_json_object(text) == expected


def test_parse_json_object_rejects_non_objects() -> None:
    for bad in (None, "", "[1, 2]", "no json"):
        with pytest.raises(ValueError):
            parse_json_object(bad)


def test_cost_estimate_uses_registry_and_reports_unknown() -> None:
    reg = ModelRegistry(
        extra={
            "paid": ModelInfo(
                name="paid",
                provider="azure_openai",
                kind="chat",
                input_per_million=1.0,
                cached_input_per_million=0.1,
                output_per_million=4.0,
            )
        }
    )
    usage = Usage(input_tokens=1_000_000, cached_input_tokens=500_000, output_tokens=250_000)
    assert estimate_cost("paid", "azure_openai", usage, reg) == pytest.approx(0.5 + 0.05 + 1.0)
    assert estimate_cost("qwen2.5:3b", "ollama", usage, reg) == 0.0
    assert estimate_cost("mystery", "azure_openai", usage, reg) is None


def test_ledger_summary_and_latency() -> None:
    from app.llmops.cost_tracking import LedgerRow

    ledger = CostLedger()
    ledger.record(
        LedgerRow(
            operation="chat",
            model="m",
            provider="p",
            usage=Usage(input_tokens=5),
            latency_ms=10,
            cost_usd=None,
        )
    )
    ledger.record(
        LedgerRow(
            operation="chat",
            model="m",
            provider="p",
            usage=Usage(output_tokens=7),
            latency_ms=30,
            cost_usd=0.01,
            ok=False,
        )
    )
    s = ledger.summary()
    assert s["calls"] == 2 and s["calls_with_unknown_price"] == 1
    assert s["by_model"]["m"]["errors"] == 1 and s["by_model"]["m"]["avg_latency_ms"] == 20

    rec = LatencyRecorder()
    for v in (1, 2, 3, 4, 100):
        rec.observe("x", v)
    assert rec.summary()["x"]["p95_ms"] == 100
    assert percentile([5, 1, 3], 0.5) == 3


def test_schema_sent_to_server_is_simplified() -> None:
    from app.llm.openai_chat import simplify_schema
    from app.rag.generation.generator import GeneratedAnswer

    simple = simplify_schema(GeneratedAnswer.model_json_schema())
    text = str(simple)
    assert "$ref" not in text and "$defs" not in text and "maxLength" not in text
    assert simple["properties"]["citations"]["items"]["properties"]["quote"] == {"type": "string"}
    kept = simplify_schema({"type": "object", "properties": {"title": {"type": "string", "title": "Title"}}})
    assert kept["properties"] == {"title": {"type": "string"}}


def test_server_error_on_schema_falls_back_to_json_object() -> None:
    req = httpx.Request("POST", "http://x")
    crash = openai.InternalServerError("runner stopped", response=httpx.Response(500, request=req), body=None)
    client = _client([crash, _response('{"a": 1}')])
    OpenAIChatProvider(client, "m", "ollama").chat(
        [ChatMessage(role="user", content="x")], json_schema={"type": "object"}
    )
    assert client.chat.completions.kwargs[1]["response_format"] == {"type": "json_object"}
