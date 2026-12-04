"""Aegis console: sign-in and system status.

Run from the frontend folder (so .streamlit/config.toml is picked up):
    cd frontend && streamlit run Home.py
"""

from __future__ import annotations

import streamlit as st

from aegis_ui import client

st.set_page_config(page_title="Aegis", page_icon=":material/shield:", layout="wide")
client.sidebar_identity()

st.title("Aegis")
st.caption("Question answering and research over your documents, with citations and access control.")

left, right = st.columns([3, 2], gap="large")

with left:
    if st.session_state.get("me"):
        me = st.session_state["me"]
        st.subheader("You are signed in")
        st.write(f"User **{me['user_id']}** in tenant **{me['tenant_id']}**.")
        st.write("Permissions: " + ", ".join(f"`{p}`" for p in me["permissions"]))
        st.page_link("pages/1_Documents.py", label="Go to documents", icon=":material/description:")
        st.page_link("pages/2_Ask.py", label="Ask a question", icon=":material/forum:")
    else:
        st.subheader("Sign in")
        mode = st.radio("Method", ["Development token", "Paste a token (Entra ID)"], horizontal=True)
        if mode == "Development token":
            st.caption("Only works when the API runs in local mode with the dev-token endpoint enabled.")
            with st.form("dev-login"):
                c1, c2 = st.columns(2)
                user = c1.text_input("User id", value="alice")
                tenant = c2.text_input("Tenant", value="corvane")
                roles = st.multiselect("Roles", ["viewer", "contributor", "admin"], default=["contributor"])
                groups = st.text_input("Groups (comma-separated)", value="")
                submitted = st.form_submit_button("Sign in", type="primary")
            if submitted:
                try:
                    tok = client.post(
                        "/api/v1/auth/dev-token",
                        json={"user_id": user, "tenant_id": tenant, "roles": roles,
                              "groups": [g.strip() for g in groups.split(",") if g.strip()]},
                    )
                    st.session_state["token"] = tok["access_token"]
                    st.session_state["me"] = client.get("/api/v1/auth/me")
                    st.rerun()
                except client.APIError as exc:
                    client.show_error(exc)
        else:
            token = st.text_area("Access token", height=120, help="An access token issued by Microsoft Entra ID for the Aegis API.")
            if st.button("Use token", type="primary") and token.strip():
                st.session_state["token"] = token.strip()
                try:
                    st.session_state["me"] = client.get("/api/v1/auth/me")
                    st.rerun()
                except client.APIError as exc:
                    st.session_state.pop("token", None)
                    client.show_error(exc)

with right:
    st.subheader("System status")
    try:
        ready = client.get("/ready")
        status_ok = ready["status"] == "ready"
    except client.APIError as exc:
        ready, status_ok = None, False
        st.error(f"API not ready: {exc.message}")
    except Exception:
        ready, status_ok = None, False
        st.error(f"Cannot reach the API at {client.API_URL}.")
    if ready:
        st.markdown(("🟢 " if status_ok else "🔴 ") + ("Ready" if status_ok else "Not ready"))
        cfg = ready["config"]
        st.table(
            {
                "Setting": ["Auth", "Vector store", "Chat model", "Answer mode", "Embeddings", "Reranker", "Hybrid search"],
                "Value": [cfg["auth_mode"], cfg["vector_store"], cfg["llm_model"] or "none", cfg["generation_mode"],
                          cfg["embedding_model"], cfg["reranker"], str(cfg["hybrid"])],
            }
        )
