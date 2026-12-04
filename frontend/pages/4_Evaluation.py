"""Evaluation results produced by `aegis-eval`."""

from __future__ import annotations

import streamlit as st

from aegis_ui import client

st.set_page_config(page_title="Evaluation · Aegis", page_icon=":material/monitoring:", layout="wide")
client.sidebar_identity()
client.require_login()

st.title("Evaluation")
st.caption("Results of `aegis-eval` on the synthetic dataset in data/eval. "
           "Deterministic metrics are computed by code; judge metrics are a model's opinion.")

try:
    data = client.get("/api/v1/evaluation/results")
except client.APIError as exc:
    client.show_error(exc)
    st.stop()

latest = data.get("latest")
if not latest:
    st.info("No results yet. Run `aegis-eval` (see docs/EVALUATION.md), then reload this page.")
    st.stop()

env = latest.get("environment", {})
st.markdown(
    f"Latest run **{latest.get('label')}** · {str(latest.get('created_at', ''))[:19].replace('T', ' ')} · "
    f"model `{env.get('llm')}` · embeddings `{env.get('embeddings')}` · store `{env.get('vector_store')}`"
)

rag = latest.get("rag", [])
metrics = ["recall@5", "precision@5", "mrr", "hit@5", "ndcg@5", "fact_coverage", "citation_precision",
           "citation_recall", "refusal_correct", "leak_free"]
rows, seen = [], set()
for run in data["runs"]:  # newest first; keep the latest result of each (run label, configuration)
    if run["file"] == "evaluation_results.json":
        continue
    for config, summ in (run["summary"].get("rag") or {}).items():
        key = (run["label"], config)
        if key in seen:
            continue
        seen.add(key)
        d = summ["deterministic"]
        rows.append({"run": run["label"], "config": config, **{m: d.get(m) for m in metrics},
                     "errors": summ.get("errors", 0), "p95 ms": (summ.get("latency_ms") or {}).get("p95")})
if rows:
    st.subheader("Retrieval and answers by configuration")
    st.caption("Latest result of every run label. Retrieval metrics do not depend on the chat model; "
               "runs labelled 'retrieval' use extractive answers.")
    st.dataframe(rows, hide_index=True, use_container_width=True)
    chart = {f"{r['run']} / {r['config']}": {m: r[m] or 0 for m in ("recall@5", "precision@5", "mrr")} for r in rows}
    st.bar_chart(chart, stack=False, height=320)
if rag:
    judged = [(r["label"], r["summary"].get("llm_judge")) for r in rag if r["summary"].get("llm_judge")]
    if judged:
        st.subheader("LLM judge (model opinion)")
        st.caption(f"Judge model: {env.get('judge_model')}")
        st.dataframe([{"config": c, **j} for c, j in judged], hide_index=True, use_container_width=True)

    with st.expander("Per-category results"):
        pick = st.selectbox("Configuration", [r["label"] for r in rag])
        cats = next(r for r in rag if r["label"] == pick)["summary"]["by_category"]
        st.dataframe([{"category": k, **v} for k, v in cats.items()], hide_index=True, use_container_width=True)
    with st.expander("Per-case rows"):
        pick2 = st.selectbox("Configuration ", [r["label"] for r in rag])
        st.dataframe(next(r for r in rag if r["label"] == pick2)["cases"], use_container_width=True)

agents = latest.get("agents")
if agents:
    st.subheader("Agents")
    s = agents["summary"]
    cols = st.columns(5)
    cols[0].metric("Pass rate", f"{s.get('pass_rate', 0):.0%}")
    cols[1].metric("Task completion", f"{s.get('task_completion', 0):.0%}")
    cols[2].metric("Tool selection", f"{s.get('tool_selection_accuracy', 0):.0%}")
    cols[3].metric("Invalid tool calls", s.get("invalid_tool_calls", 0))
    cols[4].metric("p95 latency", f"{s.get('latency_ms', {}).get('p95', 0):.0f} ms")
    st.dataframe(agents["cases"], hide_index=True, use_container_width=True)

if latest.get("comparison"):
    st.subheader("Against the baseline")
    comp = latest["comparison"]
    st.write(f"Regressions: {', '.join(comp['regressions']) or 'none'}")
    st.write(f"Improvements: {', '.join(comp['improvements']) or 'none'}")

with st.expander("Older runs"):
    st.dataframe([{"file": r["file"], "label": r["label"], "created": r["created_at"]} for r in data["runs"]],
                 hide_index=True, use_container_width=True)
