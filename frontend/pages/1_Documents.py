"""Document library: upload, browse, inspect chunks, delete."""

from __future__ import annotations

import streamlit as st

from aegis_ui import client

st.set_page_config(page_title="Documents · Aegis", page_icon=":material/description:", layout="wide")
client.sidebar_identity()
me = client.require_login()
can_write = "documents:write" in me["permissions"]

st.title("Documents")

if can_write:
    with st.expander("Upload a document", expanded=False):
        with st.form("upload", clear_on_submit=True):
            files = st.file_uploader("PDF, TXT, Markdown or DOCX", type=["pdf", "txt", "md", "docx"], accept_multiple_files=True)
            c1, c2 = st.columns(2)
            visibility = c1.selectbox("Visibility", ["tenant", "restricted"],
                                      help="tenant: everyone in your tenant. restricted: you, admins, and the groups below.")
            groups = c2.text_input("Allowed groups (restricted only)", placeholder="leadership, hr")
            tags = st.text_input("Tags", placeholder="policy, security")
            replace = st.checkbox("Replace a document with the same name")
            go = st.form_submit_button("Upload", type="primary")
        if go and files:
            for f in files:
                try:
                    doc = client.post(
                        "/api/v1/documents/upload",
                        files={"file": (f.name, f.getvalue())},
                        data={"visibility": visibility, "allowed_groups": groups, "tags": tags, "replace": str(replace).lower()},
                    )
                    msg = f"Uploaded {doc['name']}: {doc['chunk_count']} chunks."
                    if doc["injection_flagged"]:
                        st.warning(msg + " It contains instruction-like text; those parts will be hidden from the model.")
                    else:
                        st.success(msg)
                except client.APIError as exc:
                    st.error(f"{f.name}: {exc.message}")

try:
    docs = client.get("/api/v1/documents", limit=200)["items"]
except client.APIError as exc:
    client.show_error(exc)
    st.stop()

if not docs:
    st.info("No documents yet." + (" Upload one above." if can_write else ""))
    st.stop()

st.dataframe(
    [
        {
            "Name": d["name"],
            "Type": d["content_type"].split("/")[-1].split(".")[-1],
            "Pages": d["page_count"] or "",
            "Chunks": d["chunk_count"],
            "Visibility": d["visibility"],
            "Tags": ", ".join(d["tags"]),
            "Owner": d["owner_id"],
            "Flagged": "yes" if d["injection_flagged"] else "",
            "Uploaded": d["created_at"][:16].replace("T", " "),
        }
        for d in docs
    ],
    use_container_width=True,
    hide_index=True,
)

st.subheader("Inspect")
names = {d["name"]: d for d in docs}
choice = st.selectbox("Document", list(names))
doc = names[choice]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Chunks", doc["chunk_count"])
c2.metric("Pages", doc["page_count"] or "–")
c3.metric("Version", doc["version"])
c4.metric("Size", f"{doc['size_bytes'] / 1024:.1f} KB")
if doc["injection_flagged"]:
    st.warning("Flagged patterns: " + ", ".join(doc["injection_families"]))

if st.toggle("Show chunks"):
    detail = client.get(f"/api/v1/documents/{doc['id']}", include_chunks="true")
    for ch in detail["chunks"][:50]:
        page = f" · page {ch['page_number']}" if ch["page_number"] else ""
        with st.container(border=True):
            st.caption(f"chunk {ch['chunk_index']}{page}")
            st.write(ch["text"])

if can_write and st.button("Delete this document", type="secondary"):
    try:
        client.delete(f"/api/v1/documents/{doc['id']}")
        st.success(f"Deleted {doc['name']}.")
        st.rerun()
    except client.APIError as exc:
        client.show_error(exc)
