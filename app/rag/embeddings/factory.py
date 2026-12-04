"""Builds the configured embedding provider."""

from __future__ import annotations

import openai

from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.rag.embeddings.base import EmbeddingProvider
from app.rag.embeddings.hashing import HashingEmbeddings
from app.rag.embeddings.openai_embeddings import OpenAIEmbeddings


def build_embeddings(settings: Settings) -> EmbeddingProvider:
    cfg = settings.embeddings
    if cfg.provider == "hashing":
        return HashingEmbeddings(cfg.dimensions)
    if cfg.provider == "azure_openai":
        from app.llm.factory import build_azure_openai_client

        deployment = settings.azure_openai.embedding_deployment
        if not deployment:
            raise ConfigurationError(
                "Azure embeddings selected but AEGIS_AZURE_OPENAI__EMBEDDING_DEPLOYMENT is not set"
            )
        azure_client = build_azure_openai_client(settings)
        return OpenAIEmbeddings(
            azure_client, deployment, "azure_openai", dimensions=cfg.dimensions, batch_size=cfg.batch_size
        )
    client = openai.OpenAI(
        base_url=cfg.base_url,
        api_key=cfg.api_key.get_secret_value(),
        timeout=settings.llm.timeout_seconds,
        max_retries=settings.llm.max_retries,
    )
    return OpenAIEmbeddings(
        client, cfg.model, cfg.provider, dimensions=cfg.dimensions, batch_size=cfg.batch_size
    )
