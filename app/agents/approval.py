"""Human approval for high-risk tool calls.

Adapted from NirDiamant/GenAI_Agents, ``all_agents_tutorials/human_in_the_loop_approval_agent.ipynb``
(``ApprovalDecision``, ``classify_risk``, ``audit``, ``run_until_pause``,
``resume_with_decision``; custom non-commercial license, see THIRD_PARTY_NOTICES.md).

Kept from the original:
* decisions are limited to ``approve``, ``reject`` and ``modify`` (modify must carry new args);
* reads are low risk, anything that changes state is high risk and pauses;
* the paused request is plain, serialisable data;
* every step appends a timestamped audit event;
* modified arguments are validated again before anything runs.

Changed for Aegis:
* argument validation uses the tool's Pydantic input model instead of hand-written checks;
* the request is stored with the run in the database (the notebook used an in-memory
  checkpointer), so the decision can arrive in a later HTTP request;
* only an admin of the same tenant may decide, and by default not the person who asked.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from app.agents.tools.base import ToolInput, ToolSpec
from app.core.exceptions import AuthorizationError, ConflictError, ValidationFailed
from app.security.authorization import Permission, has_permission
from app.security.principal import Principal


class ApprovalDecision(BaseModel):
    decision: Literal["approve", "reject", "modify"]
    reason: str = Field(default="", max_length=500)
    modified_args: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _modify_needs_args(self) -> ApprovalDecision:
        if self.decision == "modify" and self.modified_args is None:
            raise ValueError("modify requires modified_args")
        return self


def audit_event(event: str, **details: Any) -> dict[str, Any]:
    return {"event": event, "at": datetime.now(UTC).isoformat(), **details}


def classify_risk(spec: ToolSpec) -> str:
    return spec.risk


def build_approval_request(
    spec: ToolSpec, args: ToolInput, *, step_id: str, requester: Principal, preview: dict[str, Any]
) -> dict[str, Any]:
    return {
        "step_id": step_id,
        "tool": spec.name,
        "args": args.model_dump(),
        "risk": classify_risk(spec),
        "target": preview,
        "requested_by": requester.user_id,
        "requested_at": datetime.now(UTC).isoformat(),
        "allowed_decisions": ["approve", "reject", "modify"],
    }


def check_reviewer(
    reviewer: Principal, run_tenant: str, requester_id: str, *, allow_self_approval: bool
) -> None:
    if reviewer.tenant_id != run_tenant:
        raise AuthorizationError("Run not found")
    if not has_permission(reviewer, Permission.AGENTS_APPROVE):
        raise AuthorizationError("Only tenant admins can approve sensitive actions")
    if reviewer.user_id == requester_id and not allow_self_approval:
        raise AuthorizationError("You cannot approve your own request")


def resolve_decision(
    pending: dict[str, Any] | None, decision: ApprovalDecision, spec: ToolSpec, reviewer: Principal
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Return (outcome, args_to_run, audit_events). outcome is 'rejected' or 'authorized'."""
    if not pending:
        raise ConflictError("This run is not waiting for approval")
    events: list[dict[str, Any]] = []
    args = deepcopy(pending["args"])
    if decision.decision == "reject":
        events.append(audit_event("action_rejected", reviewer=reviewer.user_id, reason=decision.reason))
        return "rejected", args, events
    if decision.decision == "modify":
        try:
            candidate = spec.input_model.model_validate(decision.modified_args)
        except ValidationError as exc:
            raise ValidationFailed(f"Modified arguments are invalid: {exc.errors()[0]['msg']}") from exc
        events.append(
            audit_event(
                "action_modified", reviewer=reviewer.user_id, before=args, after=candidate.model_dump()
            )
        )
        args = candidate.model_dump()
    events.append(audit_event("action_authorized", reviewer=reviewer.user_id, decision=decision.decision))
    return "authorized", args, events
