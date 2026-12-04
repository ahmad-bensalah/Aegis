"""Grounded question answering."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.dependencies import get_container, require
from app.api.schemas import ErrorResponse, RAGQueryRequest
from app.core.container import Container
from app.rag.models import RAGAnswer
from app.security.authorization import Permission
from app.security.principal import Principal

router = APIRouter(prefix="/api/v1/rag", tags=["rag"])


@router.post(
    "/query",
    response_model=RAGAnswer,
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
    },
)
def rag_query(
    body: RAGQueryRequest,
    principal: Principal = Depends(require(Permission.RAG_QUERY)),
    container: Container = Depends(get_container),
) -> RAGAnswer:
    """Answer from the documents the caller can read, with verified citations.

    ``answered=false`` with a ``refusal_reason`` means the evidence was not good enough;
    that is a normal result, not an error.
    """
    return container.rag.query(
        principal,
        body.question,
        options=body.options,
        filters=body.filters,
        conversation_id=body.conversation_id,
    )
