"""Liveness and readiness probes. Neither needs authentication; neither returns secrets."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.api.dependencies import get_container
from app.api.schemas import HealthResponse, ReadyResponse
from app.core.container import Container

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """The process is up. Used as the container liveness probe."""
    return HealthResponse(status="ok")


@router.get("/ready", response_model=ReadyResponse, responses={503: {"model": ReadyResponse}})
def ready(container: Container = Depends(get_container)) -> JSONResponse:
    """Dependencies are reachable: database and vector store. Model servers are not called."""
    checks: dict[str, str] = {}
    try:
        container.db.ping()
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"
    checks["vector_store"] = "ok" if container.store.healthy() else "error"
    s = container.settings
    body = ReadyResponse(
        status="ready" if all(v == "ok" for v in checks.values()) else "not_ready",
        checks=checks,
        config={
            "environment": s.environment,
            "auth_mode": s.auth.mode,
            "vector_store": container.store.name,
            "llm_provider": s.llm.provider,
            "llm_model": container.llm.model if container.llm else None,
            "generation_mode": "llm" if container.llm else "extractive",
            "embedding_model": container.embeddings.name,
            "reranker": s.retrieval.reranker,
            "hybrid": s.retrieval.hybrid,
        },
    )
    return JSONResponse(body.model_dump(), status_code=200 if body.status == "ready" else 503)
