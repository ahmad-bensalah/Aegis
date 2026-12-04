"""Audit log: who did what, to which resource, with what outcome.

Audit rows are written for security-relevant events: uploads, deletions, denied access,
blocked injection attempts, tool calls that needed approval, approval decisions. Details are
redacted before they are stored.
"""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger, request_id_var
from app.security.data_protection import redact_mapping
from app.security.principal import Principal
from app.storage.models import AuditRow
from app.storage.repositories import AuditRepository

log = get_logger("aegis.audit")


class AuditLogger:
    def __init__(self, repo: AuditRepository):
        self.repo = repo

    def record(
        self,
        action: str,
        *,
        principal: Principal | None = None,
        outcome: str = "success",
        resource_type: str | None = None,
        resource_id: str | None = None,
        **details: Any,
    ) -> None:
        safe = redact_mapping(details)
        row = AuditRow(
            tenant_id=principal.tenant_id if principal else None,
            user_id=principal.user_id if principal else None,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            request_id=request_id_var.get(),
            details=safe,
        )
        try:
            self.repo.write(row)
        except Exception:  # an audit failure must be visible but must not hide the original result
            log.exception("audit_write_failed", action=action)
        log.info(
            "audit", action=action, outcome=outcome, resource_type=resource_type, resource_id=resource_id
        )
