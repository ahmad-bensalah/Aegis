"""Builds the configured chat provider, or None when ``llm.provider == "none"``.

With ``none``, the platform still works: answers are extractive (sentences copied from the
evidence, with citations), query rewriting is off and the agent planner is rule-based. The
API reports ``generation_mode: "extractive"`` so nobody mistakes it for model output.
"""

from __future__ import annotations

from typing import Any

import openai

from app.core.config import Settings, langsmith_enabled
from app.core.exceptions import ConfigurationError
from app.llm.base import LLMProvider
from app.llm.openai_chat import OpenAIChatProvider

AZURE_COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"


def traced(client: Any) -> Any:
    """Wrap an OpenAI client for LangSmith tracing when LANGSMITH_TRACING=true (no-op otherwise)."""
    if not langsmith_enabled():
        return client
    from langsmith.wrappers import wrap_openai

    return wrap_openai(client)


def build_azure_openai_client(settings: Settings) -> openai.AzureOpenAI:
    cfg = settings.azure_openai
    if not cfg.endpoint:
        raise ConfigurationError("Azure OpenAI selected but AEGIS_AZURE_OPENAI__ENDPOINT is not set")
    common: dict[str, Any] = {
        "azure_endpoint": cfg.endpoint,
        "api_version": cfg.api_version,
        "timeout": settings.llm.timeout_seconds,
        "max_retries": settings.llm.max_retries,
    }
    if cfg.use_entra_id:
        try:
            from azure.identity import DefaultAzureCredential, get_bearer_token_provider
        except ImportError as exc:  # pragma: no cover - optional extra
            raise ConfigurationError("Entra ID auth for Azure OpenAI needs the 'azure' extra") from exc
        provider = get_bearer_token_provider(DefaultAzureCredential(), AZURE_COGNITIVE_SCOPE)
        return traced(openai.AzureOpenAI(azure_ad_token_provider=provider, **common))
    if cfg.api_key is None:
        raise ConfigurationError(
            "Azure OpenAI needs AEGIS_AZURE_OPENAI__API_KEY or AEGIS_AZURE_OPENAI__USE_ENTRA_ID=true"
        )
    return traced(openai.AzureOpenAI(api_key=cfg.api_key.get_secret_value(), **common))


def build_llm(settings: Settings) -> LLMProvider | None:
    cfg = settings.llm
    if cfg.provider == "none":
        return None
    if cfg.provider == "azure_openai":
        deployment = settings.azure_openai.chat_deployment
        if not deployment:
            raise ConfigurationError(
                "Azure OpenAI selected but AEGIS_AZURE_OPENAI__CHAT_DEPLOYMENT is not set"
            )
        azure_client = build_azure_openai_client(settings)
        return OpenAIChatProvider(
            azure_client,
            deployment,
            "azure_openai",
            temperature=cfg.temperature,
            max_tokens=cfg.max_output_tokens,
        )
    client = traced(
        openai.OpenAI(
            base_url=cfg.base_url,
            api_key=cfg.api_key.get_secret_value(),
            timeout=cfg.timeout_seconds,
            max_retries=cfg.max_retries,
        )
    )
    return OpenAIChatProvider(
        client,
        cfg.chat_model,
        cfg.provider,
        temperature=cfg.temperature,
        max_tokens=cfg.max_output_tokens,
        reasoning_effort=cfg.reasoning_effort,
    )
