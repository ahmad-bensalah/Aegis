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
    ans = run.get("answer")
    if ans:
        st.markdown("**Answer**")
        (st.markdown if ans["answered"] else st.warning)(ans["answer"])
        for c in ans.get("citations", []):
            page = f", p. {c['page_number']}" if c.get("page_number") else ""
            st.caption(f"[{c['marker']}] {c['document_name']}{page}: “{c['quote']}”")
    with st.expander("Audit trail"):
        st.json(run.get("audit_log", []), expanded=False)


tab_run, tab_history = st.tabs(["New task", "History"])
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
