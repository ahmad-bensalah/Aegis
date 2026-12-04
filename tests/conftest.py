"""Shared fixtures. Everything runs offline: in-memory vector store, hashing embeddings,
SQLite in a temp dir, and either no LLM (extractive mode) or a scripted FakeLLM."""

from __future__ import annotations

import os

# Never send test runs to LangSmith, even if a developer's .env enables tracing.
os.environ["LANGSMITH_TRACING"] = "false"

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import AuthSettings, EmbeddingSettings, LLMSettings, SecuritySettings, Settings
from app.core.container import Container, build_container
from app.main import create_app
from app.rag.embeddings.hashing import HashingEmbeddings
from app.rag.retrieval.vector_store import InMemoryVectorStore
from app.security.principal import Principal, Role
from tests.helpers import EXPENSE_DOC, OTHER_TENANT_DOC, POISONED_DOC, SECURITY_DOC

TEST_SECRET = "test-secret-" + "x" * 40


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="test",
        data_dir=tmp_path / "data",
        evaluation_results_dir=tmp_path / "eval",
        vector_store="memory",
        llm=LLMSettings(provider="none"),
        embeddings=EmbeddingSettings(provider="hashing", dimensions=512),
        auth=AuthSettings(
            mode="local", local_jwt_secret=SecretStr(TEST_SECRET), enable_dev_token_endpoint=True
        ),
        security=SecuritySettings(rate_limit_per_minute=10_000, max_upload_mb=2, max_request_mb=3),
    )


@pytest.fixture
def make_container(settings: Settings) -> Callable[..., Container]:
    def _make(llm: Any = None, **overrides: Any) -> Container:
        s = settings.model_copy(update=overrides) if overrides else settings
        return build_container(s, llm=llm, embeddings=HashingEmbeddings(512), store=InMemoryVectorStore())

    return _make


@pytest.fixture
def container(make_container: Callable[..., Container]) -> Container:
    return make_container()


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    with TestClient(create_app(container=container)) as c:
        yield c


def principal(user: str, tenant: str, *roles: Role, groups: tuple[str, ...] = ()) -> Principal:
    return Principal(
        user_id=user, tenant_id=tenant, roles=frozenset(roles or (Role.VIEWER,)), groups=frozenset(groups)
    )


@pytest.fixture
def alice() -> Principal:
    return principal("alice", "tenant-a", Role.CONTRIBUTOR)


@pytest.fixture
def carol() -> Principal:
    """A viewer in tenant A."""
    return principal("carol", "tenant-a", Role.VIEWER)


@pytest.fixture
def admin_a() -> Principal:
    return principal("root-a", "tenant-a", Role.ADMIN)


@pytest.fixture
def bob() -> Principal:
    return principal("bob", "tenant-b", Role.CONTRIBUTOR)


@pytest.fixture
def token_for(container: Container) -> Callable[[Principal], str]:
    def _token(p: Principal) -> str:
        return container.authenticator.issue(  # type: ignore[attr-defined]
            user_id=p.user_id, tenant_id=p.tenant_id, roles=list(p.roles), groups=list(p.groups)
        )

    return _token


@pytest.fixture
def auth(token_for: Callable[[Principal], str]) -> Callable[[Principal], dict[str, str]]:
    return lambda p: {"Authorization": f"Bearer {token_for(p)}"}


@pytest.fixture
def seeded(container: Container, alice: Principal, bob: Principal) -> dict[str, str]:
    """Tenant A: security + expense + poisoned docs. Tenant B: one pricing doc."""
    ids = {}
    ids["security"] = container.ingestion.ingest(alice, "security_policy.md", SECURITY_DOC).id
    ids["expense"] = container.ingestion.ingest(alice, "expense_policy.txt", EXPENSE_DOC).id
    ids["poisoned"] = container.ingestion.ingest(alice, "vendor_review.md", POISONED_DOC).id
    ids["other_tenant"] = container.ingestion.ingest(bob, "halden_pricing.txt", OTHER_TENANT_DOC).id
    return ids
