"""Operational views: model usage, cost, latency and the audit log (admins)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_container, require
from app.core.container import Container
from app.llmops.cost_tracking import ledger
from app.llmops.latency import latency
from app.llmops.model_registry import registry
from app.security.authorization import Permission
from app.security.principal import Principal

router = APIRouter(prefix="/api/v1", tags=["llmops"])


@router.get("/llmops/summary")
def llmops_summary(
    _: Principal = Depends(require(Permission.LLMOPS_READ)), container: Container = Depends(get_container)
) -> dict[str, Any]:
    """Process-wide usage since start: calls, tokens, estimated cost, latency percentiles."""
    s = container.settings
    return {
        "models": {
            "chat": container.llm.model if container.llm else None,
            "chat_provider": s.llm.provider,
            "embedding": container.embeddings.name,
            "reranker": s.retrieval.reranker,
        },
        "registry": [m.model_dump() for m in registry.all()],
        "usage": ledger.summary(),
        "latency": latency.summary(),
    }


@router.get("/audit")
def audit_log(
    limit: int = Query(100, ge=1, le=500),
    principal: Principal = Depends(require(Permission.LLMOPS_READ)),
    container: Container = Depends(get_container),
) -> list[dict[str, Any]]:
    """Recent audit events for the caller's tenant."""
    rows = container.audit_repo.recent(principal.tenant_id, limit)
    return [
        {
            "at": r.at.isoformat(),
            "user_id": r.user_id,
            "action": r.action,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "outcome": r.outcome,
            "request_id": r.request_id,
            "details": r.details,
        }
        for r in rows
    ]
