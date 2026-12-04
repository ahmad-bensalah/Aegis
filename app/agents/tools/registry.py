"""Tool registry and the guarded execution path.

``execute`` is the only way an agent can run a tool. In order:

1. the tool must be registered **and** in the configured allowlist;
2. the principal must hold the tool's permission;
3. arguments are validated against the input model (unknown keys rejected);
4. high-risk tools are never executed here unless ``approved=True`` is passed by the
   orchestrator after a human decision; otherwise ``ApprovalRequired`` is raised;
5. the handler runs with a timeout; its output is validated against the output model.

Timeout note: Python threads cannot be killed. A timed-out handler keeps running in the
background until it returns; its result is discarded. Handlers here only read data, so the
cost is wasted work, not inconsistent state.
"""

from __future__ import annotations

import contextvars
import json
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

from pydantic import ValidationError

from app.agents.tools.base import ToolContext, ToolInput, ToolResult, ToolSpec
from app.core.exceptions import AuthorizationError, ToolExecutionError, ValidationFailed
from app.llmops.latency import latency
from app.llmops.tracing import span
from app.security.authorization import has_permission
from app.security.principal import Principal


class UnknownTool(ValidationFailed):
    code = "unknown_tool"


class ToolTimeout(ToolExecutionError):
    code = "tool_timeout"
    status_code = 504


class ApprovalRequired(Exception):
    def __init__(self, spec: ToolSpec, args: ToolInput):
        super().__init__(f"{spec.name} requires approval")
        self.spec = spec
        self.tool_args = args


def parse_arguments(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise ValidationFailed("Tool arguments are not valid JSON") from exc
    if not isinstance(value, dict):
        raise ValidationFailed("Tool arguments must be a JSON object")
    return value


class ToolRegistry:
    def __init__(self, specs: list[ToolSpec], allowlist: list[str], timeout_seconds: float):
        self._specs = {s.name: s for s in specs}
        unknown = set(allowlist) - set(self._specs)
        if unknown:
            raise ValueError(f"allowlist names unknown tools: {sorted(unknown)}")
        self.allowlist = frozenset(allowlist)
        self.timeout = timeout_seconds
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="aegis-tool")

    def get(self, name: str) -> ToolSpec:
        if name not in self._specs or name not in self.allowlist:
            raise UnknownTool(f"Tool '{name[:64]}' is not available")
        return self._specs[name]

    def available_for(self, principal: Principal) -> list[ToolSpec]:
        return [
            s
            for n, s in self._specs.items()
            if n in self.allowlist and has_permission(principal, s.permission)
        ]

    def validate(
        self, principal: Principal, name: str, raw_args: str | dict[str, Any] | None
    ) -> tuple[ToolSpec, ToolInput]:
        spec = self.get(name)
        if not has_permission(principal, spec.permission):
            raise AuthorizationError(f"Not allowed to use tool '{name}'")
        try:
            args = spec.input_model.model_validate(parse_arguments(raw_args))
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'args'}: {e['msg']}" for e in exc.errors()[:5]
            )
            raise ValidationFailed(f"Invalid arguments for {name}: {problems}") from exc
        return spec, args

    def execute(
        self,
        ctx: ToolContext,
        name: str,
        raw_args: str | dict[str, Any] | None,
        *,
        approved: bool = False,
    ) -> ToolResult:
        spec, args = self.validate(ctx.principal, name, raw_args)
        if spec.risk == "high" and not approved:
            raise ApprovalRequired(spec, args)
        start = time.perf_counter()
        with span("agent.tool", tool=name, risk=spec.risk) as s:
            # Run in a copy of the caller's context so request ids, OpenTelemetry spans and
            # LangSmith run trees follow the call into the worker thread.
            future = self._pool.submit(contextvars.copy_context().run, spec.handler, ctx, args)
            try:
                result: ToolResult = future.result(timeout=self.timeout)
            except FutureTimeout as exc:
                s.set_attribute("tool.timeout", True)
                raise ToolTimeout(f"Tool '{name}' did not finish within {self.timeout:.0f}s") from exc
            finally:
                latency.observe(f"tool.{name}", (time.perf_counter() - start) * 1000)
            # Re-validate: a handler bug must not hand the agent unvalidated data.
            result.output = spec.output_model.model_validate(result.output.model_dump())
        return result
