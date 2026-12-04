"""Aegis as an MCP server.

Exposes four read-only tools. Nothing administrative (upload, delete, approvals) and no
filesystem or network access is exposed.

| Tool | What it does |
|---|---|
| search_knowledge_base | hybrid search, returns passages with ids |
| ask_aegis | grounded answer with verified citations |
| retrieve_source | one passage by chunk id |
| summarize_document | cited summary of one document |

Authentication
--------------
* **Streamable HTTP** (the deployable transport): every request needs
  ``Authorization: Bearer <token>``. ``AegisTokenVerifier`` checks it with the same
  authenticator as the REST API (local JWT or Entra ID). Each tool call re-derives the
  principal from that verified token, so tenant isolation and ACLs are the same as the API.
* **stdio** (local clients such as desktop apps): a pipe carries no headers, so the server
  reads one token from ``AEGIS_MCP_TOKEN`` at start-up, verifies it, and serves that one
  principal for the life of the process. The process boundary is the security boundary.

Built against the ``mcp`` 2.x SDK (``mcp.server.MCPServer``); the 1.x ``FastMCP`` import
used by the GenAI_Agents example no longer exists in 2.x.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Awaitable, Callable
from typing import Any, ParamSpec, TypeVar

import anyio
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl, BaseModel, Field

from app.core.container import Container
from app.core.exceptions import AegisError, AuthenticationError, NotFoundError
from app.core.logging import get_logger
from app.rag.retrieval.pipeline import RetrievalOptions
from app.security.authorization import Permission, require_permission
from app.security.principal import Principal

log = get_logger("aegis.mcp")
P = ParamSpec("P")
R = TypeVar("R")

DOC_ID = re.compile(r"^[a-f0-9]{32}$")
CHUNK_ID = re.compile(r"^[a-f0-9]{32}:[0-9]{4,6}$")


# --- outputs ------------------------------------------------------------------------------
class PassageOut(BaseModel):
    chunk_id: str
    document_id: str
    document_name: str
    page_number: int | None = None
    score: float
    text: str


class SearchOut(BaseModel):
    query: str
    results: list[PassageOut]


class CitationOut(BaseModel):
    marker: int
    document_name: str
    page_number: int | None = None
    chunk_id: str
    quote: str


class AnswerOut(BaseModel):
    answer: str
    answered: bool
    citations: list[CitationOut]
    generation_mode: str
    refusal_reason: str | None = None


# --- auth ---------------------------------------------------------------------------------
class AegisTokenVerifier(TokenVerifier):
    """Verifies bearer tokens with the Aegis authenticator (local JWT or Entra ID)."""

    def __init__(self, container: Container):
        self.container = container

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            principal = await anyio.to_thread.run_sync(self.container.authenticator.verify, token)
        except AuthenticationError:
            return None
        return AccessToken(
            token=token,
            client_id=principal.user_id,
            scopes=["aegis.read"],
            subject=principal.user_id,
            claims={"tid": principal.tenant_id},
        )


class PrincipalResolver:
    def __init__(self, container: Container, stdio_principal: Principal | None):
        self.container = container
        self.stdio_principal = stdio_principal

    def current(self) -> Principal:
        access = get_access_token()
        if access is not None:
            return self.container.authenticator.verify(access.token)
        if self.stdio_principal is not None:
            return self.stdio_principal
        raise AuthenticationError("No authenticated caller")


def _safe(fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Turn internal failures into short, safe error messages for the MCP client."""

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await fn(*args, **kwargs)
        except AegisError as exc:
            raise ValueError(f"{exc.code}: {exc.message}") from None
        except ValueError:
            raise
        except Exception as exc:
            log.exception("mcp_tool_failed", tool=fn.__name__)
            raise ValueError(f"internal_error ({type(exc).__name__})") from None

    return wrapper


def _answer_out(answer: Any) -> AnswerOut:
    return AnswerOut(
        answer=answer.answer,
        answered=answer.answered,
        citations=[
            CitationOut(
                marker=c.marker,
                document_name=c.document_name,
                page_number=c.page_number,
                chunk_id=c.chunk_id,
                quote=c.quote,
            )
            for c in answer.citations
        ],
        generation_mode=answer.generation_mode,
        refusal_reason=answer.refusal_reason,
    )


# --- server -------------------------------------------------------------------------------
def build_mcp_server(
    container: Container, *, stdio_principal: Principal | None = None, http: bool = True
) -> MCPServer:
    s = container.settings
    resolver = PrincipalResolver(container, stdio_principal)
    kwargs: dict[str, Any] = {}
    if http:
        issuer = s.mcp.issuer_url or (
            f"https://login.microsoftonline.com/{s.auth.entra_tenant_id}/v2.0"
            if s.auth.mode == "entra"
            else "http://127.0.0.1:8000"
        )
        kwargs["token_verifier"] = AegisTokenVerifier(container)
        kwargs["auth"] = AuthSettings(
            issuer_url=AnyHttpUrl(issuer),
            resource_server_url=AnyHttpUrl(s.mcp.public_url),
            required_scopes=["aegis.read"],
            # Audience is checked by the Aegis authenticator itself (Entra app id / local aud).
            validate_token_resource=False,
        )
    mcp = MCPServer(
        "aegis",
        instructions=(
            "Aegis searches and answers questions over the caller's document library. "
            "Answers include verified citations; answered=false means the documents do not contain the answer."
        ),
        version="0.1.0",
        **kwargs,
    )

    @mcp.tool()
    @_safe
    async def search_knowledge_base(
        query: str = Field(min_length=2, max_length=500, description="What to search for"),
        top_k: int = Field(default=5, ge=1, le=10),
    ) -> SearchOut:
        """Search the documents you can access. Returns passages with chunk ids, scores and text."""
        principal = resolver.current()
        require_permission(principal, Permission.RAG_QUERY)
        hits, _ = await anyio.to_thread.run_sync(
            lambda: container.pipeline.retrieve(principal, query, options=RetrievalOptions(top_k=top_k))
        )
        return SearchOut(
            query=query,
            results=[
                PassageOut(
                    chunk_id=h.chunk.chunk_id,
                    document_id=h.chunk.document_id,
                    document_name=h.chunk.document_name,
                    page_number=h.chunk.page_number,
                    score=round(h.score, 4),
                    text=h.chunk.text[:1500],
                )
                for h in hits
            ],
        )

    @mcp.tool()
    @_safe
    async def ask_aegis(question: str = Field(min_length=2, max_length=2000)) -> AnswerOut:
        """Ask a question. The answer uses only your documents and cites them; it says so when evidence is missing."""
        principal = resolver.current()
        answer = await anyio.to_thread.run_sync(lambda: container.rag.query(principal, question))
        return _answer_out(answer)

    @mcp.tool()
    @_safe
    async def retrieve_source(
        chunk_id: str = Field(description="A chunk id returned by search_knowledge_base"),
    ) -> PassageOut:
        """Get the full text of one passage by its chunk id."""
        if not CHUNK_ID.match(chunk_id):
            raise ValueError("invalid chunk id")
        principal = resolver.current()
        require_permission(principal, Permission.DOCUMENTS_READ)
        allowed = set(container.documents.readable_ids(principal))
        chunks = [
            c
            for c in container.documents.chunks_by_ids(principal.tenant_id, [chunk_id])
            if c.document_id in allowed
        ]
        if not chunks:
            raise NotFoundError("Passage not found")
        c = chunks[0]
        return PassageOut(
            chunk_id=c.chunk_id,
            document_id=c.document_id,
            document_name=c.document_name,
            page_number=c.page_number,
            score=1.0,
            text=c.text,
        )

    @mcp.tool()
    @_safe
    async def summarize_document(
        document_id: str = Field(description="Document id (32 hex characters)"),
        focus: str | None = Field(default=None, max_length=300, description="Optional topic to focus on"),
    ) -> AnswerOut:
        """Write a short summary of one document, with citations."""
        if not DOC_ID.match(document_id):
            raise ValueError("invalid document id")
        principal = resolver.current()
        require_permission(principal, Permission.RAG_QUERY)
        if container.documents.get(principal, document_id) is None:
            raise NotFoundError("Document not found")
        question = f"Summarize this document{f', focusing on {focus}' if focus else ''}."
        answer = await anyio.to_thread.run_sync(
            lambda: container.rag.query(principal, question, filters={"document_id": document_id})
        )
        return _answer_out(answer)

    return mcp
