"""Validation of user-controlled values that are not covered by Pydantic types alone."""

from __future__ import annotations

import re
import unicodedata
from pathlib import PurePath
from typing import Any

from app.core.exceptions import ValidationFailed

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._ -]")

# Metadata keys a user may filter on. Security fields (tenant_id, owner_id, visibility,
# allowed_*) are deliberately absent: they are set by the server, never by the request.
FILTERABLE_METADATA = frozenset(
    {"document_id", "document_name", "source", "content_type", "tags", "page_number"}
)
RESERVED_METADATA = frozenset(
    {"tenant_id", "owner_id", "visibility", "allowed_users", "allowed_groups", "chunk_id", "ingested_at"}
)


def clean_text(value: str, *, max_chars: int, field: str = "text") -> str:
    value = unicodedata.normalize("NFKC", value)
    value = _CONTROL.sub("", value).strip()
    if not value:
        raise ValidationFailed(f"{field} must not be empty")
    if len(value) > max_chars:
        raise ValidationFailed(f"{field} is longer than {max_chars} characters")
    return value


def sanitize_filename(name: str | None) -> str:
    """Keep only the base name, strip path tricks and unusual characters."""
    if not name:
        raise ValidationFailed("filename is required")
    base = PurePath(name.replace("\\", "/")).name
    base = unicodedata.normalize("NFKC", base)
    base = _SAFE_FILENAME.sub("_", base).strip(" .")
    if not base or base in {".", ".."}:
        raise ValidationFailed("filename is not valid")
    return base[:200]


def validate_metadata_filters(filters: dict[str, Any] | None) -> dict[str, Any]:
    """Allow simple equality / membership filters on whitelisted keys only."""
    if not filters:
        return {}
    clean: dict[str, Any] = {}
    for key, value in filters.items():
        if key in RESERVED_METADATA:
            raise ValidationFailed(f"filter on '{key}' is not allowed")
        if key not in FILTERABLE_METADATA:
            raise ValidationFailed(f"unknown filter key '{key}'")
        if isinstance(value, list):
            if len(value) > 50 or not all(isinstance(v, str | int) for v in value):
                raise ValidationFailed(f"filter '{key}' must be a short list of strings or integers")
        elif not isinstance(value, str | int):
            raise ValidationFailed(f"filter '{key}' must be a string, integer or list")
        clean[key] = value
    return clean


def validate_tags(tags: list[str] | None) -> list[str]:
    if not tags:
        return []
    out = []
    for tag in tags[:20]:
        t = clean_text(tag, max_chars=40, field="tag").lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", t):
            raise ValidationFailed("tags may contain letters, digits, '-' and '_'")
        out.append(t)
    return out
