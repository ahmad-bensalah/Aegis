"""Agent data models: plans, tool-call records, run results, and the LangGraph state."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, TypedDict

from pydantic import BaseModel, Field

from app.rag.models import RAGAnswer, ScoredChunk
from app.security.principal import Principal


class RunStatus(StrEnum):
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    REJECTED = "rejected"
    BLOCKED = "blocked"
    FAILED = "failed"


class PlanStep(BaseModel):
    id: str = Field(pattern=r"^s[0-9]{1,2}$")
    goal: str = Field(max_length=300)
    tool: str = Field(max_length=64)
    # Values may reference earlier outputs: "$s1.chunk_ids", "$s1.document_ids[0]".
    args: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)


class ResearchPlan(BaseModel):
    needs_retrieval: bool = True
    steps: list[PlanStep] = Field(default_factory=list, max_length=12)
    missing_information: list[str] = Field(default_factory=list, max_length=10)
    rationale: str = Field(default="", max_length=1000)
    planner: str = "rule"  # "llm" or "rule"


class ToolCallRecord(BaseModel):
    step_id: str
    tool: str
    args: dict[str, Any]
    status: str  # ok | error | denied | invalid | timeout | awaiting_approval | skipped
    duration_ms: float = 0.0
    attempts: int = 1
    error: str | None = None
    output_summary: dict[str, Any] = Field(default_factory=dict)
    evidence_chunk_ids: list[str] = Field(default_factory=list)


class AgentRunResult(BaseModel):
    run_id: str
    status: RunStatus
    task: str
    plan: ResearchPlan | None = None
    steps: list[ToolCallRecord] = Field(default_factory=list)
    answer: RAGAnswer | None = None
    pending_approval: dict[str, Any] | None = None
    audit_log: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
    duration_ms: float | None = None
    trace_id: str | None = None


class AgentState(TypedDict, total=False):
    run_id: str
    principal: Principal
    task: str
    conversation_id: str | None
    started_at: float
    status: RunStatus
    plan: ResearchPlan | None
    step_index: int
    outputs: dict[str, dict[str, Any]]  # step id -> validated tool output
    tool_calls: list[ToolCallRecord]
    evidence: list[ScoredChunk]
    answers: list[RAGAnswer]
    answer: RAGAnswer | None
    pending_approval: dict[str, Any] | None
    audit_log: list[dict[str, Any]]
    error: str | None
    input_findings: list[str]
