"""Application settings.

Everything configurable lives here, read from environment variables (prefix ``AEGIS_``,
nested with ``__``) or a ``.env`` file. Example: ``AEGIS_LLM__PROVIDER=ollama``.

Provider choices are explicit. If ``llm.provider`` is ``azure_openai`` but the endpoint is
missing, startup fails with a ConfigurationError instead of quietly falling back.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LLMProviderName = Literal["ollama", "openai_compatible", "azure_openai", "none"]
EmbeddingProviderName = Literal["ollama", "openai_compatible", "azure_openai", "hashing"]
VectorStoreName = Literal["chroma", "azure_search", "memory"]
RerankerName = Literal["none", "lexical", "cross_encoder", "llm"]
FusionName = Literal["weighted", "rrf"]
AuthMode = Literal["local", "entra"]


class LLMSettings(BaseModel):
    provider: LLMProviderName = "ollama"
    # Ollama exposes an OpenAI-compatible API under /v1.
    base_url: str = "http://localhost:11434/v1"
    api_key: SecretStr = SecretStr("ollama")
    chat_model: str = "qwen2.5:3b"
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_output_tokens: int = Field(default=800, ge=16, le=8192)
    timeout_seconds: float = Field(default=60.0, gt=0)
    max_retries: int = Field(default=2, ge=0, le=5)
    # Optional OpenAI "reasoning_effort" for reasoning models (low | medium | high). Sent only when set.
    reasoning_effort: Literal["low", "medium", "high"] | None = None


class AzureOpenAISettings(BaseModel):
    endpoint: str | None = None
    api_key: SecretStr | None = None
    # When true, authenticate with Entra ID (managed identity / az login) instead of a key.
    use_entra_id: bool = False
    api_version: str = "2024-10-21"
    chat_deployment: str | None = None
    embedding_deployment: str | None = None


class EmbeddingSettings(BaseModel):
    provider: EmbeddingProviderName = "ollama"
    base_url: str = "http://localhost:11434/v1"
    api_key: SecretStr = SecretStr("ollama")
    model: str = "nomic-embed-text"
    dimensions: int = Field(default=768, ge=64, le=4096)
    batch_size: int = Field(default=32, ge=1, le=512)


class AzureSearchSettings(BaseModel):
    endpoint: str | None = None
    api_key: SecretStr | None = None
    use_entra_id: bool = False
    index_name: str = "aegis-chunks"
    semantic_configuration: str | None = "aegis-semantic"


class ChunkingSettings(BaseModel):
    # Sizes are in words (the chunker works on word windows).
    chunk_size: int = Field(default=180, ge=20, le=2000)
    chunk_overlap: int = Field(default=30, ge=0, le=500)

    @model_validator(mode="after")
    def _overlap_smaller_than_size(self) -> ChunkingSettings:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        return self


class RetrievalSettings(BaseModel):
    top_k: int = Field(default=8, ge=1, le=50)
    # Candidates fetched from each retriever before fusion.
    candidate_k: int = Field(default=24, ge=1, le=200)
    hybrid: bool = True
    fusion: FusionName = "weighted"
    # Weight of the vector score in weighted fusion; (1 - alpha) goes to BM25.
    alpha: float = Field(default=0.5, ge=0.0, le=1.0)
    rrf_k: int = Field(default=60, ge=1)
    similarity_threshold: float = Field(default=0.0, ge=0.0, le=1.0)
    # Minimum score of the best chunk; below it the system refuses to answer.
    # The score used is the reranker's (absolute) score when a reranker is on, otherwise the
    # fused score (relative to the other candidates). Calibrate with the evaluation runner.
    min_evidence_score: float = Field(default=0.3, ge=0.0, le=1.0)
    query_rewrite: bool = False
    multi_query: bool = False
    multi_query_count: int = Field(default=3, ge=1, le=6)
    reranker: RerankerName = "lexical"
    rerank_top_n: int = Field(default=5, ge=1, le=50)
    cross_encoder_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    # After reranking, drop passages scoring below this fraction of the best one, so the
    # model is not handed clearly irrelevant text. 0 disables it.
    relative_score_cutoff: float = Field(default=0.3, ge=0.0, le=1.0)
    context_window_neighbors: int = Field(default=0, ge=0, le=3)
    diversity_threshold: float | None = Field(default=0.95, ge=0.0, le=1.0)


class AuthSettings(BaseModel):
    mode: AuthMode = "local"
    # Local mode: HS256 secret used to sign and verify dev tokens.
    local_jwt_secret: SecretStr | None = None
    local_issuer: str = "aegis-local"
    local_audience: str = "aegis-api"
    token_ttl_minutes: int = Field(default=60, ge=1, le=24 * 60)
    # Expose POST /api/v1/auth/dev-token. Refused outside local mode + development.
    enable_dev_token_endpoint: bool = False
    # Entra ID mode.
    entra_tenant_id: str | None = None
    entra_audience: str | None = None  # usually api://<app-client-id>
    entra_allowed_issuers: list[str] = Field(default_factory=list)
    # Claim holding the Aegis tenant. Defaults to Entra's directory id ("tid").
    entra_tenant_claim: str = "tid"


class SecuritySettings(BaseModel):
    max_upload_mb: int = Field(default=15, ge=1, le=200)
    max_request_mb: int = Field(default=20, ge=1, le=250)
    max_query_chars: int = Field(default=2000, ge=10, le=20000)
    allowed_extensions: list[str] = Field(default_factory=lambda: [".pdf", ".txt", ".md", ".docx"])
    rate_limit_per_minute: int = Field(default=60, ge=1)
    # Score from 0 to 1 at which user input is rejected outright.
    injection_block_threshold: float = Field(default=0.8, ge=0.0, le=1.0)
    # Score at which an instruction-like span inside a document is redacted before the LLM sees it.
    injection_redact_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:8501"])


class AgentSettings(BaseModel):
    max_steps: int = Field(default=8, ge=1, le=30)
    max_tool_calls: int = Field(default=10, ge=1, le=50)
    # Tools such as compare_documents call the model; hosted models can take tens of seconds.
    tool_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    tool_retries: int = Field(default=1, ge=0, le=3)
    run_timeout_seconds: float = Field(default=180.0, gt=0, le=1800)
    # Four-eyes rule for sensitive actions: the requester cannot approve their own request.
    allow_self_approval: bool = False
    # Store a short summary of each finished run as long-term memory for that user.
    remember_runs: bool = True
    allowed_tools: list[str] = Field(
        default_factory=lambda: [
            "search_documents",
            "retrieve_document",
            "summarize_sources",
            "compare_documents",
            "get_document_metadata",
            "request_document_deletion",
        ]
    )


class MCPSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8001, ge=1, le=65535)
    # Public URL of the MCP endpoint (used in OAuth protected-resource metadata).
    public_url: str = "http://127.0.0.1:8001/mcp"
    # Authorization server that issues tokens. Defaults: the Aegis API (local mode) or Entra.
    issuer_url: str | None = None


class ObservabilitySettings(BaseModel):
    log_level: str = "INFO"
    log_json: bool = True
    # "console" prints spans, "otlp" sends them to an OTLP/HTTP collector, "none" disables export.
    trace_exporter: Literal["none", "console", "otlp"] = "none"
    otlp_endpoint: str | None = None
    service_name: str = "aegis"
    # Log prompt/document text. Off by default: logs keep sizes and hashes only.
    log_content: bool = False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AEGIS_",
        env_nested_delimiter="__",
        env_file=".env",
        extra="ignore",
    )

    environment: Literal["development", "test", "production"] = "development"
    data_dir: Path = Path("./var")
    database_url: str | None = None
    evaluation_results_dir: Path = Path("./evaluation_results")
    secret_provider: Literal["env", "keyvault"] = "env"  # noqa: S105 - provider name
    key_vault_url: str | None = None

    vector_store: VectorStoreName = "chroma"
    llm: LLMSettings = Field(default_factory=LLMSettings)
    azure_openai: AzureOpenAISettings = Field(default_factory=AzureOpenAISettings)
    embeddings: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    azure_search: AzureSearchSettings = Field(default_factory=AzureSearchSettings)
    chunking: ChunkingSettings = Field(default_factory=ChunkingSettings)
    retrieval: RetrievalSettings = Field(default_factory=RetrievalSettings)
    auth: AuthSettings = Field(default_factory=AuthSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    agents: AgentSettings = Field(default_factory=AgentSettings)
    mcp: MCPSettings = Field(default_factory=MCPSettings)
    observability: ObservabilitySettings = Field(default_factory=ObservabilitySettings)

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'aegis.db').as_posix()}"

    @property
    def chroma_path(self) -> Path:
        return self.data_dir / "chroma"

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.environment == "production":
            if self.auth.enable_dev_token_endpoint:
                raise ValueError("the dev token endpoint cannot be enabled in production")
            if self.auth.mode == "local":
                raise ValueError("local auth mode is not allowed in production; use entra")
        return self


TRACING_ENV_PREFIXES = ("LANGSMITH_", "LANGCHAIN_")


def export_tracing_env(env_file: str = ".env") -> None:
    """Copy LangSmith settings from .env into the process environment (opt-in tracing).

    LangGraph and the LangSmith SDK read ``LANGSMITH_*`` from ``os.environ`` only. Values
    already set in the environment win. Nothing happens if the file or the keys are absent.
    """
    import os

    from dotenv import dotenv_values

    if not os.path.isfile(env_file):
        return
    for key, value in dotenv_values(env_file).items():
        if value and key.startswith(TRACING_ENV_PREFIXES) and key not in os.environ:
            os.environ[key] = value


def langsmith_enabled() -> bool:
    import os

    return os.environ.get("LANGSMITH_TRACING", "").lower() == "true" and bool(
        os.environ.get("LANGSMITH_API_KEY")
    )


@lru_cache
def get_settings() -> Settings:
    export_tracing_env()
    return Settings()
