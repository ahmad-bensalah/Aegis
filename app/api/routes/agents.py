"""Agent runs, run inspection, and approval decisions."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.agents.approval import ApprovalDecision
from app.agents.state import AgentRunResult
from app.agents.tools.base import ToolSpec
from app.agents.workflows.graph import describe as describe_graph
from app.api.dependencies import get_container, get_principal, require
from app.api.schemas import AgentRunRequest, ErrorResponse
from app.core.container import Container
from app.security.authorization import Permission
from app.security.principal import Principal

router = APIRouter(prefix="/api/v1/agents", tags=["agents"])
ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse},
    403: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}


@router.post("/run", response_model=AgentRunResult, responses=ERRORS)
def run_agent(
    body: AgentRunRequest,
    principal: Principal = Depends(require(Permission.AGENTS_RUN)),
    container: Container = Depends(get_container),
) -> AgentRunResult:
    """Plan, execute tools, and answer. Runs synchronously and returns the full trace.

    A run that reaches a high-risk tool stops with ``status=awaiting_approval``.
    """
    return container.orchestrator.start(principal, body.task, body.conversation_id)


@router.get("/runs", response_model=list[AgentRunResult], responses=ERRORS)
def list_runs(
    limit: int = Query(20, ge=1, le=100),
    principal: Principal = Depends(require(Permission.AGENTS_RUN)),
    container: Container = Depends(get_container),
) -> list[AgentRunResult]:
    """Your runs (admins: every run in the tenant), newest first."""
    return container.orchestrator.list_runs(principal, limit)


@router.get("/runs/{run_id}", response_model=AgentRunResult, responses=ERRORS)
def get_run(
    run_id: str,
    principal: Principal = Depends(get_principal),
    container: Container = Depends(get_container),
) -> AgentRunResult:
    return container.orchestrator.get(principal, run_id)


@router.post("/runs/{run_id}/approval", response_model=AgentRunResult, responses=ERRORS)
def decide_approval(
    run_id: str,
    decision: ApprovalDecision,
    principal: Principal = Depends(require(Permission.AGENTS_APPROVE)),
    container: Container = Depends(get_container),
) -> AgentRunResult:
    """Approve, reject or modify a paused high-risk action (tenant admins only)."""
    return container.orchestrator.decide(principal, run_id, decision)


@router.get("/tools")
def list_tools(
    principal: Principal = Depends(get_principal), container: Container = Depends(get_container)
) -> dict[str, object]:
    """Tools available to the caller, with their input schemas, and the workflow diagram."""

    def describe(spec: ToolSpec) -> dict[str, object]:
        return {
            "name": spec.name,
            "description": spec.description,
            "risk": spec.risk,
            "permission": spec.permission.value,
            "input_schema": spec.input_model.model_json_schema(),
        }

    return {
        "tools": [describe(s) for s in container.registry.available_for(principal)],
        "workflow_mermaid": describe_graph(container.orchestrator.graph)["mermaid"],
    }


@router.get("/workflow")
def workflow(
    _: Principal = Depends(get_principal), container: Container = Depends(get_container)
) -> dict[str, Any]:
    """The agent workflow as LangGraph compiled it: nodes, edges (conditional or not) and Mermaid."""
    return describe_graph(container.orchestrator.graph)
