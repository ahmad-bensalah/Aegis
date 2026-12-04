"""Service wiring (composition root).

``build_container`` creates every service once, from Settings. Tests pass explicit
providers (in-memory store, hashing embeddings, no LLM or a scripted fake) through the
keyword arguments; nothing is monkey-patched.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import SecretStr

from app.agents.memory.store import AgentMemory
from app.agents.orchestrator import AgentOrchestrator
from app.agents.planner import Planner
from app.agents.rag_agent import RAGAgent
from app.agents.researcher import ResearchAgent
from app.agents.tools.document_tools import TOOLS, ToolServices
from app.agents.tools.registry import ToolRegistry
from app.core.config import Settings
from app.llm.base import LLMProvider
from app.llm.factory import build_llm
from app.rag.embeddings.base import EmbeddingProvider
from app.rag.embeddings.factory import build_embeddings
from app.rag.generation.generator import GroundedGenerator
from app.rag.ingestion.service import IngestionService
from app.rag.retrieval.keyword import BM25KeywordIndex
from app.rag.retrieval.pipeline import RetrievalPipeline
from app.rag.retrieval.vector_store import InMemoryVectorStore, VectorStore
from app.rag.service import RAGService
from app.security.audit import AuditLogger
from app.security.authentication import Authenticator, build_authenticator
from app.security.rate_limit import SlidingWindowRateLimiter
from app.security.secrets import SecretProvider, build_secret_provider
from app.storage.db import Database
from app.storage.repositories import (
    AuditRepository,
    ConversationRepository,
    DocumentRepository,
    MemoryRepository,
    RunRepository,
)

_UNSET: Any = object()

# Settings that may come from Key Vault when they are not set in the environment.
SECRET_FIELDS = [
    ("auth", "local_jwt_secret", "AEGIS_AUTH__LOCAL_JWT_SECRET"),
    ("azure_openai", "api_key", "AEGIS_AZURE_OPENAI__API_KEY"),
    ("azure_search", "api_key", "AEGIS_AZURE_SEARCH__API_KEY"),
]


def apply_secrets(settings: Settings, provider: SecretProvider) -> Settings:
    if provider.name == "env":
        return settings  # pydantic-settings already read the environment
    for section, field, key in SECRET_FIELDS:
        sub = getattr(settings, section)
        if getattr(sub, field) is None and (value := provider.get(key)):
            setattr(settings, section, sub.model_copy(update={field: SecretStr(value)}))
    return settings


def build_vector_store(settings: Settings) -> VectorStore:
    if settings.vector_store == "memory":
        return InMemoryVectorStore()
    if settings.vector_store == "azure_search":
        from app.rag.retrieval.azure_search_store import AzureSearchVectorStore

        store = AzureSearchVectorStore(settings.azure_search, settings.embeddings.dimensions)
        store.ensure_index()
        return store
    from app.rag.retrieval.chroma_store import ChromaVectorStore

    return ChromaVectorStore(settings.chroma_path)


@dataclass
class Container:
    settings: Settings
    db: Database
    documents: DocumentRepository
    runs: RunRepository
    conversations: ConversationRepository
    memories: MemoryRepository
    audit: AuditLogger
    audit_repo: AuditRepository
    authenticator: Authenticator
    secrets: SecretProvider
    embeddings: EmbeddingProvider
    llm: LLMProvider | None
    store: VectorStore
    keyword_index: BM25KeywordIndex
    pipeline: RetrievalPipeline
    ingestion: IngestionService
    rag: RAGService
    registry: ToolRegistry
    orchestrator: AgentOrchestrator
    rate_limiter: SlidingWindowRateLimiter


def build_container(
    settings: Settings,
    *,
    llm: LLMProvider | None = _UNSET,
    embeddings: EmbeddingProvider | None = None,
    store: VectorStore | None = None,
    authenticator: Authenticator | None = None,
) -> Container:
    secrets = build_secret_provider(settings.secret_provider, settings.key_vault_url)
    settings = apply_secrets(settings, secrets)
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    db = Database(settings.resolved_database_url)
    db.create_all()
    documents = DocumentRepository(db)
    runs = RunRepository(db)
    conversations = ConversationRepository(db)
    memories = MemoryRepository(db)
    audit_repo = AuditRepository(db)
    audit = AuditLogger(audit_repo)

    llm_provider = build_llm(settings) if llm is _UNSET else llm
    embedder = embeddings or build_embeddings(settings)
    vector_store = store or build_vector_store(settings)
    keyword_index = BM25KeywordIndex(documents)

    pipeline = RetrievalPipeline(settings, documents, vector_store, keyword_index, embedder, llm_provider)
    ingestion = IngestionService(settings, documents, vector_store, keyword_index, embedder, audit)
    rag = RAGService(settings, pipeline, llm_provider, conversations, audit)

    generator = GroundedGenerator(llm_provider, min_evidence_score=settings.retrieval.min_evidence_score)
    registry = ToolRegistry(TOOLS, settings.agents.allowed_tools, settings.agents.tool_timeout_seconds)
    services = ToolServices(
        settings=settings, repo=documents, pipeline=pipeline, generator=generator, ingestion=ingestion
    )
    orchestrator = AgentOrchestrator(
        settings=settings,
        registry=registry,
        planner=Planner(llm_provider, registry, documents),
        researcher=ResearchAgent(registry, services, settings.agents.tool_retries),
        rag_agent=RAGAgent(generator),
        memory=AgentMemory(conversations, memories),
        runs=runs,
        docs=documents,
        audit=audit,
        screen_input=rag.screen_input,
    )
    return Container(
        settings=settings,
        db=db,
        documents=documents,
        runs=runs,
        conversations=conversations,
        memories=memories,
        audit=audit,
        audit_repo=audit_repo,
        authenticator=authenticator or build_authenticator(settings.auth),
        secrets=secrets,
        embeddings=embedder,
        llm=llm_provider,
        store=vector_store,
        keyword_index=keyword_index,
        pipeline=pipeline,
        ingestion=ingestion,
        rag=rag,
        registry=registry,
        orchestrator=orchestrator,
        rate_limiter=SlidingWindowRateLimiter(settings.security.rate_limit_per_minute),
    )
