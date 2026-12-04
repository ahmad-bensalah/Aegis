"""The authenticated caller.

A Principal is built only from a verified token (see authentication.py). Nothing in a
request body, query string or LLM output can create or change one.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Role(StrEnum):
    VIEWER = "viewer"
    CONTRIBUTOR = "contributor"
    ADMIN = "admin"


class Principal(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    tenant_id: str = Field(min_length=1, max_length=128)
    roles: frozenset[Role] = frozenset({Role.VIEWER})
    groups: frozenset[str] = frozenset()
    display_name: str | None = None
    auth_method: str = "local"

    def has_role(self, role: Role) -> bool:
        return role in self.roles

    @property
    def is_admin(self) -> bool:
        return Role.ADMIN in self.roles
