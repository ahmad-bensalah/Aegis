"""RAG chat with citations and a view of the retrieved evidence."""

from __future__ import annotations

import uuid

import streamlit as st

from aegis_ui import client

st.set_page_config(page_title="Ask · Aegis", page_icon=":material/forum:", layout="wide")
client.sidebar_identity()
client.require_login()

st.title("Ask")
st.caption("Answers use only the documents you can access. Each claim cites its source.")

if "chat" not in st.session_state:
    st.session_state["chat"] = {"id": f"conv-{uuid.uuid4().hex[:16]}", "turns": []}
chat = st.session_state["chat"]

with st.sidebar:
    st.subheader("Retrieval")
    hybrid = st.toggle("Hybrid search (vector + BM25)", value=True)
    reranker = st.selectbox("Reranker", ["lexical", "none", "cross_encoder", "llm"])
    top_k = st.slider("Passages", 1, 12, 6)
    rewrite = st.toggle("Rewrite the query (needs a model)", value=False)
    if st.button("New conversation", use_container_width=True):
        st.session_state.pop("chat")
        st.rerun()


def describe_finding(code: str) -> str:
    """Turn the API's finding codes into a sentence a reader understands."""
    if code.startswith("redacted_instructions_in:"):
        n = code.split(":")[1].split("_")[0]
        return (f"{n} retrieved passage(s) contained text aimed at the assistant. "
                "It was removed before the model read the passage.")
    if code.startswith("input:"):
        return f"Your question matched a suspicious pattern ({code[6:].replace('_', ' ')}); it was allowed but logged."
    kind, _, detail = code.partition(":")
    labels = {"markdown_image": "An image link", "external_link": "An external link", "external_url": "A URL",
              "system_prompt_leak": "Text from the system instructions", "secret_in_output": "A credential-like value"}
    return f"{labels.get(kind, kind)} was removed from the answer" + (f" ({detail})." if detail else ".")


def render_answer(ans: dict) -> None:
    if ans["answered"]:
        st.markdown(ans["answer"])
    else:
        st.warning(ans["answer"])
        if ans.get("refusal_reason"):
            st.caption(f"Reason: {ans['refusal_reason'].replace('_', ' ')}")
    meta = [f"mode: {ans['generation_mode']}"]
    if ans.get("model"):
        meta.append(f"model: {ans['model']}")
    if ans.get("retrieval"):
        meta.append(f"{ans['retrieval']['timings_ms'].get('total', 0):.0f} ms")
    st.caption(" · ".join(meta))
    if ans["citations"]:
        groups: dict[int, list[dict]] = {}
        for c in ans["citations"]:
            groups.setdefault(c["marker"], []).append(c)
        with st.expander(f"Sources ({len(groups)})", expanded=True):
            for marker, cites in sorted(groups.items()):
                first = cites[0]
                page = f", page {first['page_number']}" if first.get("page_number") else ""
                st.markdown(f"**[{marker}] {first['document_name']}**{page}")
                for c in cites:
                    st.caption(f"“{c['quote']}”")
    notes = [describe_finding(f) for f in ans.get("security_findings", [])]
    if notes:
        st.info("  \n".join(notes), icon=":material/shield:")
    if ans.get("evidence"):
        with st.expander("Retrieved passages and scores"):
            st.dataframe(
                [
                    {
                        "Document": e["chunk"]["document_name"],
                        "Page": e["chunk"]["page_number"] or "",
                        "Score": round(e["score"], 3),
                        **{k: v for k, v in e["scores"].items()},
                        "Text": e["chunk"]["text"][:160],
                    }
                    for e in ans["evidence"]
                ],
                hide_index=True,
                use_container_width=True,
            )
            if ans.get("retrieval"):
                st.json(ans["retrieval"], expanded=False)


for turn in chat["turns"]:
    with st.chat_message(turn["role"]):
        if turn["role"] == "user":
            st.write(turn["content"])
        else:
            render_answer(turn["content"])

question = st.chat_input("Ask about your documents")
if question:
    chat["turns"].append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.write(question)
    with st.chat_message("assistant"), st.spinner("Searching and checking sources..."):
        try:
            ans = client.post(
                "/api/v1/rag/query",
                json={
                    "question": question,
                    "conversation_id": chat["id"],
                    "options": {"hybrid": hybrid, "reranker": reranker, "top_k": top_k, "query_rewrite": rewrite},
                },
            )
            render_answer(ans)
            chat["turns"].append({"role": "assistant", "content": ans})
        except client.APIError as exc:
            client.show_error(exc)
