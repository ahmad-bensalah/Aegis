"""Research agent: executes one plan step through the tool registry and records what happened."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from app.agents.approval import build_approval_request
from app.agents.planner import resolve_refs
from app.agents.state import PlanStep, ToolCallRecord
from app.agents.tools.base import ToolContext, ToolResult
from app.agents.tools.document_tools import RequestDeletionInput, ToolServices, preview_deletion
from app.agents.tools.registry import ApprovalRequired, ToolRegistry, ToolTimeout
from app.core.exceptions import AegisError, AuthorizationError, NotFoundError, ProviderError, ValidationFailed
from app.core.logging import get_logger
from app.security.principal import Principal

log = get_logger("aegis.agent")

RETRYABLE = (ToolTimeout, ProviderError)


@dataclass
class StepOutcome:
    record: ToolCallRecord
    result: ToolResult | None = None
    approval_request: dict[str, Any] | None = None
    events: list[dict[str, Any]] = field(default_factory=list)


def _summary(result: ToolResult) -> dict[str, Any]:
    data = result.output.model_dump()
    summary: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, list):
            summary[key] = f"{len(value)} items"
        elif isinstance(value, str) and len(value) > 200:
            summary[key] = value[:200] + "..."
        else:
            summary[key] = value
    return summary


class ResearchAgent:
    def __init__(self, registry: ToolRegistry, services: ToolServices, retries: int):
        self.registry = registry
        self.services = services
        self.retries = retries

    def run_step(
        self,
        principal: Principal,
        run_id: str,
        step: PlanStep,
        outputs: dict[str, dict[str, Any]],
        *,
        approved: bool = False,
    ) -> StepOutcome:
        args = resolve_refs(step.args, outputs)
        empty = [k for k, v in args.items() if v is None or v == []]
        if empty and step.depends_on:
            return StepOutcome(
                ToolCallRecord(
                    step_id=step.id,
                    tool=step.tool,
                    args=args,
                    status="skipped",
                    error=f"no input from earlier steps for: {', '.join(empty)}",
                )
            )

        ctx = ToolContext(principal=principal, services=self.services, run_id=run_id)
        attempts = 0
        start = time.perf_counter()
        while True:
            attempts += 1
            try:
                result = self.registry.execute(ctx, step.tool, args, approved=approved)
                record = ToolCallRecord(
                    step_id=step.id,
                    tool=step.tool,
                    args=args,
                    status="ok",
                    attempts=attempts,
                    duration_ms=round((time.perf_counter() - start) * 1000, 2),
                    output_summary=_summary(result),
                    evidence_chunk_ids=[e.chunk.chunk_id for e in result.evidence],
                )
                return StepOutcome(record, result=result)
            except ApprovalRequired as pending:
                return self._pause(principal, step, pending, args, start)
            except RETRYABLE as exc:
                if attempts <= self.retries:
                    log.info("tool_retry", tool=step.tool, attempt=attempts, error=type(exc).__name__)
                    continue
                status = "timeout" if isinstance(exc, ToolTimeout) else "error"
                return self._failed(step, args, status, exc.message, attempts, start)
            except AuthorizationError as exc:
                return self._failed(step, args, "denied", exc.message, attempts, start)
            except ValidationFailed as exc:
                return self._failed(step, args, "invalid", exc.message, attempts, start)
            except NotFoundError as exc:
                return self._failed(step, args, "error", exc.message, attempts, start)
            except AegisError as exc:
                return self._failed(step, args, "error", exc.message, attempts, start)
            except Exception as exc:  # a tool bug must not crash the run or leak internals
                log.exception("tool_crashed", tool=step.tool)
                return self._failed(
                    step, args, "error", f"tool failed ({type(exc).__name__})", attempts, start
                )

    def _failed(
        self, step: PlanStep, args: dict[str, Any], status: str, error: str, attempts: int, start: float
    ) -> StepOutcome:
        return StepOutcome(
            ToolCallRecord(
                step_id=step.id,
                tool=step.tool,
                args=args,
                status=status,
                error=error[:300],
                attempts=attempts,
                duration_ms=round((time.perf_counter() - start) * 1000, 2),
            )
        )

    def _pause(
        self,
        principal: Principal,
        step: PlanStep,
        pending: ApprovalRequired,
        args: dict[str, Any],
        start: float,
    ) -> StepOutcome:
        ctx = ToolContext(principal=principal, services=self.services)
        try:
            preview = (
                preview_deletion(ctx, pending.tool_args)
                if isinstance(pending.tool_args, RequestDeletionInput)
                else {}
            )
        except AegisError as exc:
            return self._failed(step, args, "denied", exc.message, 1, start)
        request = build_approval_request(
            pending.spec, pending.tool_args, step_id=step.id, requester=principal, preview=preview
        )
        record = ToolCallRecord(
            step_id=step.id,
            tool=step.tool,
            args=args,
            status="awaiting_approval",
            duration_ms=round((time.perf_counter() - start) * 1000, 2),
        )
        return StepOutcome(record, approval_request=request)
