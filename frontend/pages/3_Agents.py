"""Agent runs: plan, tool trace, answer, and approvals."""

from __future__ import annotations

import streamlit as st

from aegis_ui import client

st.set_page_config(page_title="Agents · Aegis", page_icon=":material/account_tree:", layout="wide")
client.sidebar_identity()
me = client.require_login()
is_admin = "agents:approve" in me["permissions"]

st.title("Research agent")
st.caption("The agent writes a plan, runs tools that are checked against your permissions, and answers with citations. "
           "Sensitive actions wait for an administrator.")

STATUS_ICON = {"completed": "✅", "awaiting_approval": "⏸️", "rejected": "⛔", "blocked": "🛡️", "failed": "❌", "running": "…"}


LABELS = {"__start__": "start", "__end__": "end", "guard": "guard\nscreen the task", "plan": "plan\nchecked tool plan",
          "act": "act\nrun one tool", "synthesize": "synthesize\ngrounded answer"}


@st.cache_data(ttl=600, show_spinner=False)
def workflow(token: str) -> dict:
    return client.get("/api/v1/agents/workflow")


def run_path(run: dict) -> list[str]:
    path = ["__start__", "guard"]
    if run["status"] == "blocked":
        return [*path, "__end__"]
    if run.get("plan"):
        path.append("plan")
    if run.get("steps"):
        path.append("act")
    if run.get("answer") and run["status"] in {"completed", "rejected"}:
        path.append("synthesize")
    if run["status"] != "running":
        path.append("__end__")
    return path


def workflow_dot(graph: dict, visited: list[str] | None = None, compact: bool = False) -> str:
    """Graphviz source for the compiled LangGraph graph; visited nodes are highlighted."""
    seen = set(visited or [])
    lines = [
        "digraph G {",
        '  rankdir=LR; bgcolor="transparent"; nodesep=0.3; ranksep=0.45;',
        '  size="7,2";' if compact else '',
        '  node [fontname="Helvetica", fontsize=14, style="rounded,filled", shape=box, color="#c9cfd8", '
        'fillcolor="#f6f7f9", fontcolor="#1f2933"];',
        '  edge [color="#9aa5b1", fontname="Helvetica", fontsize=9];',
    ]
    for n in graph["nodes"]:
        label = LABELS.get(n, n) if not compact else LABELS.get(n, n).split("\n")[0]
        shape = "ellipse" if n.startswith("__") else "box"
        fill = '"#1f4e79", fontcolor="white", color="#1f4e79"' if n in seen else '"#f6f7f9"'
        lines.append(f'  "{n}" [label="{label}", shape={shape}, fillcolor={fill}];')
    for e in graph["edges"]:
        hot = e["source"] in seen and e["target"] in seen and visited and (
            visited.index(e["target"]) == visited.index(e["source"]) + 1 or e["source"] == e["target"]
        )
        style = "dashed" if e["conditional"] else "solid"
        color = '"#1f4e79", penwidth=2' if hot else '"#9aa5b1"'
        lines.append(f'  "{e["source"]}" -> "{e["target"]}" [style={style}, color={color}];')
    lines.append("}")
    return "\n".join(lines)


def show_run(run: dict) -> None:
    st.markdown(f"**{STATUS_ICON.get(run['status'], '')} {run['status'].replace('_', ' ')}** · run `{run['run_id'][:12]}`"
                + (f" · {run['duration_ms']:.0f} ms" if run.get("duration_ms") else ""))
    if run.get("error"):
        st.error(run["error"])
    plan = run.get("plan")
    if plan:
        st.markdown(f"**Plan** ({plan['planner']} planner)" + (f": {plan['rationale']}" if plan.get("rationale") else ""))
        for s in plan["steps"]:
            st.markdown(f"- `{s['id']}` **{s['tool']}**: {s['goal']}")
        if plan.get("missing_information"):
            st.caption("Missing information: " + "; ".join(plan["missing_information"]))
    if run["steps"]:
        st.markdown("**Tool calls**")
        st.dataframe(
            [
                {
                    "Step": s["step_id"],
                    "Tool": s["tool"],
                    "Status": s["status"],
                    "ms": s["duration_ms"],
                    "Attempts": s["attempts"],
                    "Args": ", ".join(f"{k}={str(v)[:40]}" for k, v in s["args"].items()),
                    "Result": s.get("error") or ", ".join(f"{k}: {v}" for k, v in s["output_summary"].items())[:120],
                }
                for s in run["steps"]
            ],
            hide_index=True,
            use_container_width=True,
        )
    pending = run.get("pending_approval")
    if pending:
        target = pending.get("target", {})
        st.warning(f"Waiting for approval: **{pending['tool']}** on `{target.get('document_name', '?')}` "
                   f"(requested by {pending['requested_by']}).")
        if is_admin:
            reason = st.text_input("Reason", key=f"reason-{run['run_id']}")
            c1, c2 = st.columns(2)
            for col, decision, kind in ((c1, "approve", "primary"), (c2, "reject", "secondary")):
                if col.button(decision.capitalize(), key=f"{decision}-{run['run_id']}", type=kind, use_container_width=True):
                    try:
                        st.session_state["last_run"] = client.post(
                            f"/api/v1/agents/runs/{run['run_id']}/approval", json={"decision": decision, "reason": reason}
                        )
                        st.rerun()
                    except client.APIError as exc:
                        client.show_error(exc)
    try:
        graph = workflow(st.session_state.get("token", ""))
        with st.expander("Path through the LangGraph workflow", expanded=False):
            st.graphviz_chart(workflow_dot(graph, run_path(run), compact=True), use_container_width=False)
    except client.APIError:
        pass
    ans = run.get("answer")
    if ans:
        st.markdown("**Answer**")
        (st.markdown if ans["answered"] else st.warning)(ans["answer"])
        for c in ans.get("citations", []):
            page = f", p. {c['page_number']}" if c.get("page_number") else ""
            st.caption(f"[{c['marker']}] {c['document_name']}{page}: “{c['quote']}”")
    with st.expander("Audit trail"):
        st.json(run.get("audit_log", []), expanded=False)


tab_run, tab_graph, tab_history = st.tabs(["New task", "Workflow graph", "History"])
with tab_run:
    examples = [
        "Summarize the incident response runbook.",
        "Compare corvane_data_retention_policy and corvane_product_spec_orion on log retention.",
        "How long are backups kept? Also, how long are support tickets kept?",
    ]
    task = st.text_area("Task", placeholder=examples[0], height=90)
    st.caption("Examples: " + " · ".join(f"“{e}”" for e in examples))
    if st.button("Run", type="primary") and task.strip():
        with st.spinner("Planning and running tools..."):
            try:
                st.session_state["last_run"] = client.post("/api/v1/agents/run", json={"task": task})
            except client.APIError as exc:
                client.show_error(exc)
    if st.session_state.get("last_run"):
        with st.container(border=True):
            show_run(st.session_state["last_run"])

with tab_graph:
    st.caption("The agent's LangGraph state machine, read from the compiled graph (`graph.get_graph()`). "
               "Dashed edges are conditional routes; the highlighted path is the last run.")
    try:
        graph = workflow(st.session_state.get("token", ""))
        last = st.session_state.get("last_run")
        st.graphviz_chart(workflow_dot(graph, run_path(last) if last else None), use_container_width=True)
        notes = [
            ("guard", "Screens the task for prompt injection. Blocked tasks end here."),
            ("plan", "Writes every tool call up front; code checks the plan before anything runs."),
            ("act", "Runs one step through the tool registry (permission, schema, timeout); loops until the "
                    "plan is done and pauses on high-risk tools. Resumed runs enter here."),
            ("synthesize", "Builds the cited answer from the collected evidence."),
        ]
        for col, (name, text) in zip(st.columns(4), notes, strict=True):
            col.markdown(f"**{name}**")
            col.caption(text)
        with st.expander("Mermaid source (from LangGraph)"):
            st.code(graph["mermaid"], language="text")
    except client.APIError as exc:
        client.show_error(exc)

with tab_history:
    try:
        runs = client.get("/api/v1/agents/runs", limit=30)
    except client.APIError as exc:
        client.show_error(exc)
        runs = []
    waiting = [r for r in runs if r["status"] == "awaiting_approval"]
    if waiting and is_admin:
        st.info(f"{len(waiting)} run(s) waiting for your approval.")
    for r in runs:
        with st.expander(f"{STATUS_ICON.get(r['status'], '')} {r['task'][:90]}"):
            show_run(r)
