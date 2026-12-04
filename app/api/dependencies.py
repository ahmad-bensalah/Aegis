"""FastAPI dependencies: the service container and the authenticated principal."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, Request
from starlette.concurrency import run_in_threadpool

from app.core.container import Container
from app.core.exceptions import AuthenticationError
from app.core.logging import get_logger, tenant_id_var
from app.security.authentication import extract_bearer
from app.security.authorization import Permission, require_permission
from app.security.principal import Principal

log = get_logger("aegis.auth")


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container


async def get_principal(request: Request, container: Container = Depends(get_container)) -> Principal:
    # async so the tenant context variable set below is visible to the endpoint and its logs;
    # verification itself may fetch signing keys (Entra), so it runs in the thread pool.
    try:
        token = extract_bearer(request.headers.get("authorization"))
        principal = await run_in_threadpool(container.authenticator.verify, token)
    except AuthenticationError as exc:
        log.info("auth_failed", reason=exc.message, path=request.url.path)
        raise
    tenant_id_var.set(principal.tenant_id)
    return principal


def require(permission: Permission) -> Callable[..., Principal]:
    def _dependency(principal: Principal = Depends(get_principal)) -> Principal:
        require_permission(principal, permission)
        return principal

    return _dependency
