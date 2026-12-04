"""Role-based access control and document permissions.

Three layers:

* **Permissions per role** (``ROLE_PERMISSIONS``): what kind of action a role may take.
* **Document access** (``can_read_document``): tenant match first, always; then the
  document's visibility (``tenant`` = everyone in the tenant, ``restricted`` = owner, listed
  users, listed groups, and admins).
* **Tool permissions**: each agent tool names the permission it needs (see agents/tools).

The retrieval layer never filters results after the fact. It asks the document repository
for the ids this principal can read and passes them into the vector-store query, so a
document the caller cannot read is never scored, ranked or returned.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from typing import Protocol

from app.core.exceptions import AuthorizationError
from app.security.principal import Principal, Role


class Permission(StrEnum):
    DOCUMENTS_READ = "documents:read"
    DOCUMENTS_WRITE = "documents:write"
    DOCUMENTS_DELETE = "documents:delete"
    RAG_QUERY = "rag:query"
    AGENTS_RUN = "agents:run"
    AGENTS_APPROVE = "agents:approve"
    EVALUATION_READ = "evaluation:read"
    LLMOPS_READ = "llmops:read"


ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: frozenset(
        {Permission.DOCUMENTS_READ, Permission.RAG_QUERY, Permission.AGENTS_RUN, Permission.EVALUATION_READ}
    ),
    Role.CONTRIBUTOR: frozenset(
        {
            Permission.DOCUMENTS_READ,
            Permission.DOCUMENTS_WRITE,
            Permission.RAG_QUERY,
            Permission.AGENTS_RUN,
            Permission.EVALUATION_READ,
        }
    ),
    Role.ADMIN: frozenset(Permission),
}


def permissions_for(principal: Principal) -> frozenset[Permission]:
    perms: set[Permission] = set()
    for role in principal.roles:
        perms |= ROLE_PERMISSIONS.get(role, frozenset())
    return frozenset(perms)


def has_permission(principal: Principal, permission: Permission) -> bool:
    return permission in permissions_for(principal)


def require_permission(principal: Principal, permission: Permission) -> None:
    if not has_permission(principal, permission):
        raise AuthorizationError(f"Missing permission: {permission.value}")


class DocumentACL(Protocol):
    """The fields of a document that access decisions depend on."""

    # Read-only properties, so both ORM rows and pydantic records (Literal visibility) match.
    @property
    def tenant_id(self) -> str: ...
    @property
    def owner_id(self) -> str: ...
    @property
    def visibility(self) -> str: ...
    @property
    def allowed_users(self) -> list[str]: ...
    @property
    def allowed_groups(self) -> list[str]: ...


def can_read_document(principal: Principal, doc: DocumentACL) -> bool:
    if doc.tenant_id != principal.tenant_id:
        return False
    if principal.is_admin or doc.visibility == "tenant":
        return True
    if doc.owner_id == principal.user_id:
        return True
    if principal.user_id in (doc.allowed_users or []):
        return True
    return bool(set(doc.allowed_groups or []) & set(principal.groups))


def can_delete_document(principal: Principal, doc: DocumentACL) -> bool:
    if doc.tenant_id != principal.tenant_id:
        return False
    if principal.is_admin:
        return True
    return has_permission(principal, Permission.DOCUMENTS_WRITE) and doc.owner_id == principal.user_id


def filter_readable(principal: Principal, docs: Iterable[DocumentACL]) -> list[DocumentACL]:
    return [d for d in docs if can_read_document(principal, d)]
