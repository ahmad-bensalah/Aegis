from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import AuthSettings, ChunkingSettings, Settings
from app.core.exceptions import ValidationFailed
from app.security.input_validation import (
    clean_text,
    sanitize_filename,
    validate_metadata_filters,
    validate_tags,
)


def test_defaults_select_free_local_stack() -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.llm.provider == "ollama"
    assert s.embeddings.provider == "ollama"
    assert s.vector_store == "chroma"
    assert s.auth.mode == "local"
    assert s.auth.enable_dev_token_endpoint is False


def test_nested_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AEGIS_RETRIEVAL__TOP_K", "3")
    monkeypatch.setenv("AEGIS_LLM__PROVIDER", "none")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.retrieval.top_k == 3
    assert s.llm.provider == "none"


def test_chunk_overlap_must_be_smaller_than_size() -> None:
    with pytest.raises(ValidationError):
        ChunkingSettings(chunk_size=50, chunk_overlap=50)


def test_production_refuses_local_auth_and_dev_tokens() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            environment="production",
            auth=AuthSettings(
                mode="entra", entra_tenant_id="t", entra_audience="a", enable_dev_token_endpoint=True
            ),
        )


def test_clean_text_strips_control_chars_and_limits_length() -> None:
    assert clean_text("  hello\x00 world\x07 ", max_chars=50) == "hello world"
    with pytest.raises(ValidationFailed):
        clean_text("   ", max_chars=10)
    with pytest.raises(ValidationFailed):
        clean_text("x" * 11, max_chars=10)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd", "passwd"),
        ("..\\..\\windows\\system32\\a.pdf", "a.pdf"),
        ("report<script>.pdf", "report_script_.pdf"),
        ("normal name.md", "normal name.md"),
    ],
)
def test_sanitize_filename(raw: str, expected: str) -> None:
    assert sanitize_filename(raw) == expected


@pytest.mark.parametrize("bad", [None, "", "..", "/", "  ."])
def test_sanitize_filename_rejects_empty(bad: str | None) -> None:
    with pytest.raises(ValidationFailed):
        sanitize_filename(bad)


def test_metadata_filters_reject_security_fields() -> None:
    for key in ("tenant_id", "owner_id", "visibility", "allowed_groups"):
        with pytest.raises(ValidationFailed):
            validate_metadata_filters({key: "x"})
    with pytest.raises(ValidationFailed):
        validate_metadata_filters({"unknown": "x"})
    assert validate_metadata_filters({"document_name": "a.md", "page_number": 2}) == {
        "document_name": "a.md",
        "page_number": 2,
    }


def test_tags_are_normalised_and_checked() -> None:
    assert validate_tags(["Security", "hr-docs"]) == ["security", "hr-docs"]
    with pytest.raises(ValidationFailed):
        validate_tags(["bad tag!"])
