"""MCP server tests with the SDK's in-memory client (no network).

The in-memory client bypasses HTTP, so bearer-token checks are exercised separately through
``AegisTokenVerifier``; here the stdio-style fixed principal is used.
"""

from __future__ import annotations

from typing import Any

import anyio
import pytest

from app.core.container import Container
from app.mcp.server import AegisTokenVerifier, build_mcp_server
from app.security.principal import Principal

pytestmark = pytest.mark.integration
EXPECTED_TOOLS = {"search_knowledge_base", "ask_aegis", "retrieve_source", "summarize_document"}


def _run(coro_fn: Any) -> Any:
    return anyio.run(coro_fn)


def test_tool_discovery_and_schemas(container: Container, alice: Principal) -> None:
    from mcp import Client

    server = build_mcp_server(container, stdio_principal=alice, http=False)

    async def main() -> Any:
        async with Client(server) as client:
            return await client.list_tools()

    tools = _run(main).tools
    assert {t.name for t in tools} == EXPECTED_TOOLS  # nothing administrative is exposed
    search = next(t for t in tools if t.name == "search_knowledge_base")
    assert search.input_schema["properties"]["query"]["maxLength"] == 500


def test_tool_calls_respect_tenant(
    container: Container, seeded: dict[str, str], alice: Principal, bob: Principal
) -> None:
    from mcp import Client

    async def call(p: Principal, name: str, args: dict[str, Any]) -> Any:
        async with Client(build_mcp_server(container, stdio_principal=p, http=False)) as client:
            return await client.call_tool(name, args)

    found = _run(lambda: call(alice, "search_knowledge_base", {"query": "password characters"}))
    ids = {r["document_id"] for r in found.structured_content["results"]}
    assert seeded["security"] in ids and seeded["other_tenant"] not in ids

    leaked = _run(lambda: call(alice, "retrieve_source", {"chunk_id": seeded["other_tenant"] + ":0000"}))
    assert leaked.is_error

    invalid = _run(lambda: call(bob, "summarize_document", {"document_id": "../../etc/passwd"}))
    assert invalid.is_error


def test_token_verifier(container: Container, token_for: Any, alice: Principal) -> None:
    verifier = AegisTokenVerifier(container)
    good = _run(lambda: verifier.verify_token(token_for(alice)))
    assert good is not None and good.client_id == "alice" and good.claims == {"tid": "tenant-a"}
    assert _run(lambda: verifier.verify_token("not-a-token")) is None
