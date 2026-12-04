"""Operations (admins): model usage, cost, latency, audit log, and active settings."""

from __future__ import annotations

import streamlit as st

from aegis_ui import client

st.set_page_config(page_title="Operations · Aegis", page_icon=":material/speed:", layout="wide")
client.sidebar_identity()
me = client.require_login()

st.title("Operations")
if "llmops:read" not in me["permissions"]:
    st.info("This page is for tenant administrators.")
    st.stop()

try:
    summary = client.get("/api/v1/llmops/summary")
except client.APIError as exc:
    client.show_error(exc)
    st.stop()

usage = summary["usage"]
c = st.columns(4)
c[0].metric("Model calls", usage["calls"])
unpriced = usage["calls_with_unknown_price"]
c[1].metric("Estimated cost", f"${usage['total_cost_usd']:.4f}" + (" +?" if unpriced else ""),
            help="Calls to models without a price in the model registry are not counted.")
c[2].metric("Calls with unknown price", unpriced)
c[3].metric("Model calls failed", sum(int(v.get("errors", 0)) for v in usage["by_model"].values()))
st.caption(f"Chat model: `{summary['models']['chat'] or 'none'}` · embeddings: `{summary['models']['embedding']}` · "
           "counters cover this API process since it started; local models are priced at 0.")

st.subheader("Usage by model")
st.dataframe([{"model": m, **v} for m, v in usage["by_model"].items()], hide_index=True, use_container_width=True)

st.subheader("Latency by stage")
lat = summary["latency"]
st.dataframe([{"stage": k, **v} for k, v in sorted(lat.items())], hide_index=True, use_container_width=True)

st.subheader("Audit log")
try:
    audit = client.get("/api/v1/audit", limit=200)
    st.dataframe(audit, hide_index=True, use_container_width=True)
except client.APIError as exc:
    client.show_error(exc)

with st.expander("Active configuration"):
    st.json(client.get("/ready")["config"])
    st.json(summary["models"])
