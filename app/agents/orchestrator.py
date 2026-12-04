"""Agent orchestrator: owns the workflow, its limits, persistence and approvals.

Responsibilities:
* screen the task, plan, execute steps, synthesize (via the LangGraph workflow);
* enforce limits: plan length, tool calls per run, run wall-clock time, graph recursion;
* persist every run (plan, tool-call records, answer, audit trail) so it can be inspected
  with ``GET /api/v1/agents/runs/{run_id}`` and resumed after an approval;
* apply approval decisions for high-risk steps.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from langgraph.errors import GraphRecursionError

from app.agents.approval import ApprovalDecision, audit_event, check_reviewer, resolve_decision
from app.agents.memory.store import AgentMemory
from app.agents.planner import Planner
from app.agents.rag_agent import RAGAgent
from app.agents.researcher import ResearchAgent
from app.agents.state import AgentRunResult, AgentState, ResearchPlan, RunStatus, ToolCallRecord
from app.agents.tools.registry import ToolRegistry
from app.agents.workflows.graph import build_workflow
from app.core.config import Settings
from app.core.exceptions import (
    AegisError,
    ConflictError,
    NotFoundError,
    PromptInjectionDetected,
    ProviderError,
)
from app.core.logging import get_logger
from app.llmops.latency import latency
from app.llmops.tracing import current_trace_id, span
from app.rag.generation.generator import refusal
from app.rag.models import RAGAnswer, ScoredChunk
from app.security.audit import AuditLogger
from app.security.authorization import Permission, require_permission
from app.security.input_validation import clean_text
from app.security.principal import Principal
from app.storage.models import AgentRunRow
from app.storage.repositories import DocumentRepository, RunRepository

log = get_logger("aegis.orchestrator")


class AgentOrchestrator:
    def __init__(
        self,
        settings: Settings,
        registry: ToolRegistry,
        planner: Planner,
        researcher: ResearchAgent,
        rag_agent: RAGAgent,
        memory: AgentMemory,
        runs: RunRepository,
        docs: DocumentRepository,
        audit: AuditLogger,
        screen_input: Any,
    ):
        self.settings = settings
        self.registry = registry
        self.planner = planner
        self.researcher = researcher
        self.rag_agent = rag_agent
        self.memory = memory
        self.runs = runs
        self.docs = docs
        self.audit = audit
        self.screen_input = screen_input
        self.limits = settings.agents
        self.graph = build_workflow(self)

    # ------------------------------------------------------------------ graph nodes ---
    def node_guard(self, state: AgentState) -> dict[str, Any]:
        try:
            findings = self.screen_input(state["principal"], state["task"], field="task")
        except PromptInjectionDetected as exc:
            return {
                "status": RunStatus.BLOCKED,
                "error": exc.message,
                "audit_log": [
                    *state.get("audit_log", []),
                    audit_event("task_blocked", reason="prompt_injection"),
                ],
            }
        return {"input_findings": findings}

    def node_plan(self, state: AgentState) -> dict[str, Any]:
        principal = state["principal"]
        with span("agent.plan", run_id=state["run_id"]):
            context = (
                self.memory.as_prompt_context(principal, state["task"]) if self.limits.remember_runs else ""
            )
            plan, notes = self.planner.plan(principal, state["task"], context)
        events = [audit_event("plan_created", planner=plan.planner, steps=len(plan.steps))]
        events += [audit_event("plan_note", note=n) for n in notes]
        max_steps = self.limits.max_steps
        if len(plan.steps) > max_steps:
            events.append(audit_event("plan_truncated", kept=max_steps, dropped=len(plan.steps) - max_steps))
            plan = plan.model_copy(update={"steps": plan.steps[:max_steps]})
        return {"plan": plan, "step_index": 0, "audit_log": [*state.get("audit_log", []), *events]}

    def node_act(self, state: AgentState) -> dict[str, Any]:
        plan = state.get("plan")
        index = state.get("step_index", 0)
        if plan is None or index >= len(plan.steps):
            return {}
        calls = list(state.get("tool_calls", []))
        audit_log = list(state.get("audit_log", []))
        step = plan.steps[index]

        if time.monotonic() - state["started_at"] > self.limits.run_timeout_seconds:
            return {
                "status": RunStatus.FAILED,
                "error": "run timed out",
                "audit_log": [*audit_log, audit_event("run_timeout")],
            }
        executed = sum(1 for c in calls if c.status not in {"skipped"})
        if executed >= self.limits.max_tool_calls:
            calls.append(
                ToolCallRecord(
                    step_id=step.id,
                    tool=step.tool,
                    args=step.args,
                    status="skipped",
                    error="tool call limit reached",
                )
            )
            return {
                "tool_calls": calls,
                "step_index": index + 1,
                "audit_log": [
                    *audit_log,
                    audit_event("tool_limit_reached", limit=self.limits.max_tool_calls),
                ],
            }

        with span("agent.step", run_id=state["run_id"], step=step.id, tool=step.tool):
            outcome = self.researcher.run_step(
                state["principal"], state["run_id"], step, state.get("outputs", {})
            )
        calls.append(outcome.record)
        audit_log.append(audit_event("tool_call", step=step.id, tool=step.tool, status=outcome.record.status))
        update: dict[str, Any] = {"tool_calls": calls, "audit_log": audit_log, "step_index": index + 1}

        if outcome.approval_request is not None:
            audit_log.append(audit_event("approval_requested", step=step.id, tool=step.tool))
            update.update(
                status=RunStatus.AWAITING_APPROVAL,
                pending_approval=outcome.approval_request,
                step_index=index,
            )
            return update
        if outcome.result is not None:
            update["outputs"] = {**state.get("outputs", {}), step.id: outcome.result.output.model_dump()}
            update["evidence"] = [*state.get("evidence", []), *outcome.result.evidence]
            if outcome.result.answer is not None:
                update["answers"] = [*state.get("answers", []), outcome.result.answer]
        return update

    def node_synthesize(self, state: AgentState) -> dict[str, Any]:
        with span("agent.synthesize", run_id=state["run_id"]):
            history = self.memory.history(state["principal"], state.get("conversation_id"))
            try:
                answer = self.rag_agent.compose(
                    state["task"],
                    state.get("plan"),
                    state.get("tool_calls", []),
                    state.get("outputs", {}),
                    state.get("answers", []),
                    state.get("evidence", []),
                    history,
                )
            except ProviderError as exc:
                # The tool trace is still useful; report the failed generation as a refusal.
                answer = refusal("generation_failed", state.get("evidence", []), "llm", None)
                answer.security_findings.append(f"provider_error:{exc.code}")
        if state.get("input_findings"):
            answer.security_findings += [f"input:{f}" for f in state["input_findings"]]
        return {"answer": answer, "status": RunStatus.COMPLETED}

    # ------------------------------------------------------------------ public API ----
    def start(self, principal: Principal, task: str, conversation_id: str | None = None) -> AgentRunResult:
        require_permission(principal, Permission.AGENTS_RUN)
        task = clean_text(task, max_chars=self.settings.security.max_query_chars, field="task")
        run_id = uuid.uuid4().hex
        self.runs.create(
            AgentRunRow(
                id=run_id,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                task=task,
                status=RunStatus.RUNNING.value,
            )
        )
        state: AgentState = {
            "run_id": run_id,
            "principal": principal,
            "task": task,
            "conversation_id": conversation_id,
            "started_at": time.monotonic(),
            "status": RunStatus.RUNNING,
            "plan": None,
            "step_index": 0,
            "outputs": {},
            "tool_calls": [],
            "evidence": [],
            "answers": [],
            "audit_log": [audit_event("run_started", user=principal.user_id)],
        }
        return self._execute(principal, state)

    def get(self, principal: Principal, run_id: str) -> AgentRunResult:
        row = self.runs.get(principal, run_id)
        if row is None:
            raise NotFoundError("Run not found")
        return self._to_result(row)

    def list_runs(self, principal: Principal, limit: int = 50) -> list[AgentRunResult]:
        return [self._to_result(r) for r in self.runs.list_for_user(principal, limit)]

    def decide(self, reviewer: Principal, run_id: str, decision: ApprovalDecision) -> AgentRunResult:
        row = self.runs.get(reviewer, run_id)
        if row is None:
            raise NotFoundError("Run not found")
        if row.status != RunStatus.AWAITING_APPROVAL.value or not row.pending_approval:
            raise ConflictError("This run is not waiting for approval")
        pending = row.pending_approval
        check_reviewer(
            reviewer, row.tenant_id, row.user_id, allow_self_approval=self.limits.allow_self_approval
        )
        spec = self.registry.get(pending["tool"])
        outcome, args, events = resolve_decision(pending, decision, spec, reviewer)
        self.audit.record(
            "agent.approval_decided",
            principal=reviewer,
            resource_type="agent_run",
            resource_id=run_id,
            decision=decision.decision,
            tool=spec.name,
        )
        audit_log = [*(row.audit_log or []), *events]

        if outcome == "rejected":
            answer = RAGAnswer(
                answer=f"The requested action ({spec.name}) was rejected by a reviewer.",
                answered=False,
                generation_mode="tool",
                refusal_reason="rejected_by_reviewer",
            )
            steps = [*(row.steps or [])]
            for s in steps:
                if s.get("step_id") == pending["step_id"] and s.get("status") == "awaiting_approval":
                    s["status"] = "rejected"
            self.runs.update(
                run_id,
                row.tenant_id,
                status=RunStatus.REJECTED.value,
                pending_approval=None,
                audit_log=audit_log,
                steps=steps,
                result={"answer": answer.model_dump(mode="json")},
            )
            return self.get(reviewer, run_id)

        snapshot = pending["state"]
        requester = Principal.model_validate(pending["requester"])
        plan = ResearchPlan.model_validate(row.plan)
        index = int(snapshot["step_index"])
        approved_step = plan.steps[index].model_copy(update={"args": args})
        outcome_step = self.researcher.run_step(
            reviewer, run_id, approved_step, snapshot["outputs"], approved=True
        )
        records = [
            ToolCallRecord.model_validate(s)
            for s in (row.steps or [])
            if s.get("status") != "awaiting_approval"
        ]
        records.append(outcome_step.record)
        audit_log.append(
            audit_event("approved_action_executed", tool=spec.name, status=outcome_step.record.status)
        )
        outputs = dict(snapshot["outputs"])
        if outcome_step.result is not None:
            outputs[approved_step.id] = outcome_step.result.output.model_dump()

        state: AgentState = {
            "run_id": run_id,
            "principal": requester,
            "task": row.task,
            "conversation_id": snapshot.get("conversation_id"),
            "started_at": time.monotonic(),
            "status": RunStatus.RUNNING,
            "plan": plan,
            "step_index": index + 1,
            "outputs": outputs,
            "tool_calls": records,
            "evidence": self._restore_evidence(row.tenant_id, snapshot.get("evidence", [])),
            "answers": [],
            "audit_log": audit_log,
            "input_findings": snapshot.get("input_findings", []),
        }
        self.runs.update(run_id, row.tenant_id, pending_approval=None, status=RunStatus.RUNNING.value)
        return self._execute(requester, state, viewer=reviewer)

    # ------------------------------------------------------------------ internals -----
    def _execute(
        self, principal: Principal, state: AgentState, viewer: Principal | None = None
    ) -> AgentRunResult:
        run_id = state["run_id"]
        start = time.perf_counter()
        with span("agent.run", run_id=run_id, tenant=principal.tenant_id):
            trace_id = current_trace_id()
            # stream() yields the full state after every node, so a failure still leaves the
            # plan and the tool calls made so far in the stored trace.
            last: AgentState = state
            try:
                for snapshot in self.graph.stream(
                    state, config={"recursion_limit": self.limits.max_steps * 2 + 10}, stream_mode="values"
                ):
                    last = snapshot
                final: AgentState = last
            except GraphRecursionError:
                final = {**last, "status": RunStatus.FAILED, "error": "agent step limit exceeded"}
            except AegisError as exc:
                final = {**last, "status": RunStatus.FAILED, "error": exc.message}
            except Exception as exc:
                log.exception("agent_run_crashed", run_id=run_id)
                final = {
                    **last,
                    "status": RunStatus.FAILED,
                    "error": f"internal error ({type(exc).__name__})",
                }
        duration = round((time.perf_counter() - start) * 1000, 2)
        latency.observe("agent.run", duration)
        self._persist(principal, final, duration, trace_id)
        if final.get("status") == RunStatus.AWAITING_APPROVAL:
            self.audit.record(
                "agent.approval_requested",
                principal=principal,
                resource_type="agent_run",
                resource_id=run_id,
                tool=(final.get("pending_approval") or {}).get("tool"),
            )
        return self.get(viewer or principal, run_id)

    def _persist(
        self, principal: Principal, state: AgentState, duration_ms: float, trace_id: str | None
    ) -> None:
        status = state.get("status", RunStatus.FAILED)
        answer = state.get("answer")
        pending = state.get("pending_approval")
        if status == RunStatus.AWAITING_APPROVAL and pending is not None:
            pending = {
                **pending,
                "requester": principal.model_dump(mode="json"),
                "state": {
                    "step_index": state.get("step_index", 0),
                    "outputs": state.get("outputs", {}),
                    "evidence": [
                        {"chunk_id": e.chunk.chunk_id, "score": e.score} for e in state.get("evidence", [])
                    ],
                    "conversation_id": state.get("conversation_id"),
                    "input_findings": state.get("input_findings", []),
                },
            }
        plan = state.get("plan")
        self.runs.update(
            state["run_id"],
            principal.tenant_id,
            status=status.value if isinstance(status, RunStatus) else str(status),
            plan=plan.model_dump(mode="json") if plan else None,
            steps=[c.model_dump(mode="json") for c in state.get("tool_calls", [])],
            result={"answer": answer.model_dump(mode="json")} if answer else None,
            pending_approval=pending if status == RunStatus.AWAITING_APPROVAL else None,
            audit_log=state.get("audit_log", []),
            error=state.get("error"),
            duration_ms=duration_ms,
            trace_id=trace_id,
        )
        if status == RunStatus.COMPLETED and answer is not None:
            self.memory.add_turns(principal, state.get("conversation_id"), state["task"], answer.answer)
            if self.limits.remember_runs and answer.answered and answer.generation_mode != "tool":
                self.memory.remember_run(principal, state["run_id"], state["task"], answer.answer)

    def _restore_evidence(self, tenant_id: str, items: list[dict[str, Any]]) -> list[ScoredChunk]:
        scores = {i["chunk_id"]: float(i["score"]) for i in items}
        chunks = self.docs.chunks_by_ids(tenant_id, list(scores))
        return [ScoredChunk(chunk=c, score=scores[c.chunk_id]) for c in chunks]

    @staticmethod
    def _to_result(row: AgentRunRow) -> AgentRunResult:
        answer = (row.result or {}).get("answer")
        pending = row.pending_approval
        if pending:  # internal snapshot is not part of the public view
            pending = {k: v for k, v in pending.items() if k not in {"state", "requester"}}
        return AgentRunResult(
            run_id=row.id,
            status=RunStatus(row.status),
            task=row.task,
            plan=ResearchPlan.model_validate(row.plan) if row.plan else None,
            steps=[ToolCallRecord.model_validate(s) for s in (row.steps or [])],
            answer=RAGAnswer.model_validate(answer) if answer else None,
            pending_approval=pending,
            audit_log=row.audit_log or [],
            error=row.error,
            duration_ms=row.duration_ms,
            trace_id=row.trace_id,
        )
