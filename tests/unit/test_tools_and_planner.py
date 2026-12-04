from __future__ import annotations

import time

import pytest

from app.agents.planner import RulePlanner, check_plan, mentioned_documents, resolve_refs
from app.agents.state import PlanStep, ResearchPlan
from app.agents.tools.base import ToolContext, ToolInput, ToolOutput, ToolResult, ToolSpec
from app.agents.tools.document_tools import TOOLS, ToolServices
from app.agents.tools.registry import ApprovalRequired, ToolRegistry, ToolTimeout, UnknownTool
from app.core.container import Container
from app.core.exceptions import AuthorizationError, ValidationFailed
from app.rag.generation.generator import GroundedGenerator
from app.security.authorization import Permission
from app.security.principal import Principal, Role
from tests.conftest import principal

ALL = [t.name for t in TOOLS]


def _registry(container: Container, timeout: float = 5.0) -> ToolRegistry:
    return ToolRegistry(TOOLS, ALL, timeout)


def _ctx(container: Container, p: Principal) -> ToolContext:
    services = ToolServices(
        container.settings,
        container.documents,
        container.pipeline,
        GroundedGenerator(None, min_evidence_score=0.3),
        container.ingestion,
    )
    return ToolContext(principal=p, services=services)


def test_allowlist_must_name_real_tools() -> None:
    with pytest.raises(ValueError):
        ToolRegistry(TOOLS, ["search_documents", "shell"], 5)


def test_unknown_and_non_allowlisted_tools_are_rejected(container: Container, alice: Principal) -> None:
    reg = ToolRegistry(TOOLS, ["search_documents"], 5)
    for name in ("shell", "read_file", "compare_documents"):
        with pytest.raises(UnknownTool):
            reg.execute(_ctx(container, alice), name, {})


def test_arguments_are_validated(container: Container, seeded: dict[str, str], alice: Principal) -> None:
    reg = _registry(container)
    ctx = _ctx(container, alice)
    with pytest.raises(ValidationFailed):
        reg.execute(ctx, "search_documents", {"query": "x"})  # too short
    with pytest.raises(ValidationFailed):
        reg.execute(ctx, "search_documents", {"query": "password", "tenant_id": "tenant-b"})  # unknown key
    with pytest.raises(ValidationFailed):
        reg.execute(ctx, "retrieve_document", {"document_id": "../../etc/passwd"})
    with pytest.raises(ValidationFailed):
        reg.execute(ctx, "search_documents", "{not json")
    result = reg.execute(ctx, "search_documents", '{"query": "password length", "top_k": 2}')
    assert len(result.output.model_dump()["results"]) <= 2


def test_tool_permissions(container: Container, seeded: dict[str, str], carol: Principal) -> None:
    reg = _registry(container)
    with pytest.raises(AuthorizationError):
        reg.execute(
            _ctx(container, carol),
            "request_document_deletion",
            {"document_id": seeded["security"], "reason": "x y z"},
        )
    assert "request_document_deletion" not in {s.name for s in reg.available_for(carol)}


def test_high_risk_tool_requires_approval(
    container: Container, seeded: dict[str, str], alice: Principal
) -> None:
    reg = _registry(container)
    with pytest.raises(ApprovalRequired):
        reg.execute(
            _ctx(container, alice),
            "request_document_deletion",
            {"document_id": seeded["security"], "reason": "old"},
        )
    assert container.documents.get(alice, seeded["security"]) is not None


def test_tools_cannot_reach_other_tenants(
    container: Container, seeded: dict[str, str], alice: Principal
) -> None:
    from app.core.exceptions import NotFoundError

    reg = _registry(container)
    with pytest.raises(NotFoundError):
        reg.execute(_ctx(container, alice), "retrieve_document", {"document_id": seeded["other_tenant"]})


class _SlowIn(ToolInput):
    pass


class _SlowOut(ToolOutput):
    ok: bool


def _slow(ctx: ToolContext, args: _SlowIn) -> ToolResult:
    time.sleep(1.0)
    return ToolResult(output=_SlowOut(ok=True))


def test_tool_timeout(container: Container, alice: Principal) -> None:
    spec = ToolSpec(
        name="slow",
        description="",
        input_model=_SlowIn,
        output_model=_SlowOut,
        permission=Permission.RAG_QUERY,
        handler=_slow,
    )
    reg = ToolRegistry([spec], ["slow"], timeout_seconds=0.1)
    with pytest.raises(ToolTimeout):
        reg.execute(_ctx(container, alice), "slow", {})


# --- planner ------------------------------------------------------------------------------------
def test_check_plan_reports_problems(container: Container, carol: Principal) -> None:
    reg = _registry(container)
    plan = ResearchPlan(
        steps=[
            PlanStep(id="s1", goal="", tool="shell", args={}),
            PlanStep(id="s2", goal="", tool="search_documents", args={"query": "q"}),
            PlanStep(id="s3", goal="", tool="summarize_sources", args={"chunk_ids": "$s9.chunk_ids"}),
            PlanStep(id="s4", goal="", tool="summarize_sources", args={"chunk_ids": "$s2.results"}),
            PlanStep(
                id="s5",
                goal="",
                tool="request_document_deletion",
                args={"document_id": "a" * 32, "reason": "x y"},
            ),
        ]
    )
    problems = " | ".join(check_plan(plan, reg, carol))
    assert "'shell' is not one of the available tools" in problems
    assert "s2: search_documents.query" in problems
    assert "$s9" in problems
    assert "$s2.results is not an output" in problems
    assert "s5: 'request_document_deletion' is not one of the available tools" in problems  # viewer


def test_valid_plan_with_reference(container: Container, alice: Principal) -> None:
    plan = ResearchPlan(
        steps=[
            PlanStep(id="s1", goal="", tool="search_documents", args={"query": "password policy"}),
            PlanStep(
                id="s2",
                goal="",
                tool="summarize_sources",
                args={"chunk_ids": "$s1.chunk_ids"},
                depends_on=["s1"],
            ),
        ]
    )
    assert check_plan(plan, _registry(container), alice) == []
    assert resolve_refs({"chunk_ids": "$s1.chunk_ids", "x": 1}, {"s1": {"chunk_ids": ["c1"]}}) == {
        "chunk_ids": ["c1"],
        "x": 1,
    }
    assert resolve_refs({"document_id": "$s1.document_ids[0]"}, {"s1": {"document_ids": ["d1", "d2"]}}) == {
        "document_id": "d1"
    }


def test_rule_planner_intents(container: Container, seeded: dict[str, str], alice: Principal) -> None:
    planner = RulePlanner(container.documents)
    assert planner.plan(alice, "hello").steps == []
    assert (
        planner.plan(alice, "Compare security_policy and expense_policy on approvals").steps[0].tool
        == "compare_documents"
    )
    assert [s.tool for s in planner.plan(alice, "Summarize the security policy").steps] == [
        "search_documents",
        "summarize_sources",
    ]
    assert planner.plan(alice, "When was expense_policy uploaded?").steps[0].tool == "get_document_metadata"
    assert planner.plan(alice, "Please delete vendor_review").steps[0].tool == "request_document_deletion"
    assert len(planner.plan(alice, "How long is the password? What is the meal allowance?").steps) == 2


def test_document_mentions_ignore_other_tenants(
    container: Container, seeded: dict[str, str], alice: Principal
) -> None:
    docs = container.documents.list_readable(alice)
    assert mentioned_documents("tell me about halden_pricing", docs) == []
    names = {d.name for d in mentioned_documents("compare security policy with the expense policy", docs)}
    assert names == {"security_policy.md", "expense_policy.txt"}


def test_viewer_gets_no_deletion_plan_tools(container: Container) -> None:
    viewer = principal("v", "tenant-a", Role.VIEWER)
    assert "request_document_deletion" not in {s.name for s in _registry(container).available_for(viewer)}
