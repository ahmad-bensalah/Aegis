"""Thin HTTP client for the Aegis API, plus session helpers shared by the pages.

The UI holds a bearer token in the Streamlit session and sends it with every call. It never
talks to the database or vector store directly: everything goes through the API, with the
same authorization as any other client.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import streamlit as st

API_URL = os.environ.get("AEGIS_API_URL", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT = httpx.Timeout(180.0, connect=5.0)


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _headers() -> dict[str, str]:
    token = st.session_state.get("token")
    return {"Authorization": f"Bearer {token}"} if token else {}


def _handle(r: httpx.Response) -> Any:
    if r.status_code == 204:
        return None
    if r.is_success:
        return r.json()
    try:
        err = r.json().get("error", {})
    except ValueError:
        err = {}
    raise APIError(r.status_code, err.get("code", "error"), err.get("message", r.text[:200]))


def get(path: str, **params: Any) -> Any:
    with httpx.Client(timeout=TIMEOUT) as c:
        return _handle(c.get(f"{API_URL}{path}", headers=_headers(), params=params))


def post(path: str, json: Any = None, **kwargs: Any) -> Any:
    with httpx.Client(timeout=TIMEOUT) as c:
        return _handle(c.post(f"{API_URL}{path}", headers=_headers(), json=json, **kwargs))


def delete(path: str) -> Any:
    with httpx.Client(timeout=TIMEOUT) as c:
        return _handle(c.delete(f"{API_URL}{path}", headers=_headers()))


def require_login() -> dict[str, Any]:
    me = st.session_state.get("me")
    if not me:
        st.info("Sign in on the Home page first.")
        st.stop()
    return me


def sidebar_identity() -> None:
    me = st.session_state.get("me")
    with st.sidebar:
        if me:
            st.caption("Signed in as")
            st.markdown(f"**{me['user_id']}** · tenant `{me['tenant_id']}`")
            st.caption("Roles: " + ", ".join(me["roles"]))
            if st.button("Sign out", use_container_width=True):
                for key in ("token", "me", "chat"):
                    st.session_state.pop(key, None)
                st.rerun()
        st.caption(f"API: {API_URL}")


def show_error(exc: APIError) -> None:
    st.error(f"{exc.message} ({exc.code}, HTTP {exc.status})")
