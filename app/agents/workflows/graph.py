"""The agent workflow as an explicit LangGraph state machine.

::

    START ──(new run)──> guard ──(blocked)──> END
      │                    │
      │                    v
      │                  plan ──> act ──(more steps, within limits)──> act
      │                             │
      └──(resume after approval)──> act ──(awaiting approval / failed)──> END
                                    │
                                    v
                                synthesize ──> END

Each node is a method of the orchestrator; the graph only wires them. The graph is compiled
once and has no checkpointer: run state is persisted by the orchestrator in the database,
so a paused run survives a restart.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from langgraph.graph import END, START, StateGraph

from app.agents.state import AgentState, RunStatus

if TYPE_CHECKING:
    from app.agents.orchestrator import AgentOrchestrator


def route_start(state: AgentState) -> str:
    return "act" if state.get("plan") is not None else "guard"


def route_after_guard(state: AgentState) -> str:
    return END if state.get("status") == RunStatus.BLOCKED else "plan"


def route_after_act(state: AgentState) -> str:
    if state.get("status") in (RunStatus.AWAITING_APPROVAL, RunStatus.FAILED):
        return END
    plan = state.get("plan")
    if plan is not None and state.get("step_index", 0) < len(plan.steps):
        return "act"
    return "synthesize"


def build_workflow(orchestrator: AgentOrchestrator) -> Any:
    graph = StateGraph(AgentState)
    graph.add_node("guard", orchestrator.node_guard)
    graph.add_node("plan", orchestrator.node_plan)
    graph.add_node("act", orchestrator.node_act)
    graph.add_node("synthesize", orchestrator.node_synthesize)
    graph.add_conditional_edges(START, route_start, {"guard": "guard", "act": "act"})
    graph.add_conditional_edges("guard", route_after_guard, {"plan": "plan", END: END})
    graph.add_edge("plan", "act")
    graph.add_conditional_edges("act", route_after_act, {"act": "act", "synthesize": "synthesize", END: END})
    graph.add_edge("synthesize", END)
    return graph.compile()


def describe(compiled: Any) -> dict[str, Any]:
    """Nodes, edges and Mermaid source read from the compiled LangGraph graph (not hand-written)."""
    g = compiled.get_graph()
    return {
        "nodes": list(g.nodes),
        "edges": [
            {"source": e.source, "target": e.target, "conditional": bool(e.conditional)} for e in g.edges
        ],
        "mermaid": g.draw_mermaid(),
    }


def visited_nodes(status: str, has_plan: bool, steps: int, has_answer: bool) -> list[str]:
    """Which graph nodes a stored run passed through, for highlighting in the UI."""
    path = ["__start__", "guard"]
    if status == "blocked":
        return [*path, "__end__"]
    if has_plan:
        path.append("plan")
    if steps:
        path.append("act")
    if has_answer and status in {"completed", "rejected"}:
        path.append("synthesize")
    if status != "running":
        path.append("__end__")
    return path


def mermaid() -> str:
    """Mermaid source of the workflow, for docs and the UI."""
    return """flowchart TD
    S([start]) -->|new run| G[guard: input screening]
    S -->|resume after approval| A
    G -->|blocked| E([end])
    G --> P[plan: checked tool plan]
    P --> A[act: run next step]
    A -->|more steps| A
    A -->|awaiting approval / failed| E
    A --> Y[synthesize: grounded answer]
    Y --> E"""
