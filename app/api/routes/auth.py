"""Identity endpoints.

``POST /api/v1/auth/dev-token`` exists only for local development and demos. It is refused
unless auth mode is ``local``, the environment is not production, and
``AEGIS_AUTH__ENABLE_DEV_TOKEN_ENDPOINT=true``. In Entra mode tokens come from Microsoft
Entra ID and this endpoint always returns 404.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.dependencies import get_container, get_principal
from app.api.schemas import DevTokenRequest, MeResponse, TokenResponse
from app.core.container import Container
from app.core.exceptions import NotFoundError
from app.security.authentication import LocalJWTAuthenticator
from app.security.authorization import permissions_for
from app.security.principal import Principal

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.get("/me", response_model=MeResponse)
def me(principal: Principal = Depends(get_principal)) -> MeResponse:
    return MeResponse(
        user_id=principal.user_id,
        tenant_id=principal.tenant_id,
        roles=sorted(r.value for r in principal.roles),
        groups=sorted(principal.groups),
        permissions=sorted(p.value for p in permissions_for(principal)),
        auth_method=principal.auth_method,
    )


@router.post("/dev-token", response_model=TokenResponse, include_in_schema=False)
def dev_token(body: DevTokenRequest, container: Container = Depends(get_container)) -> TokenResponse:
    s = container.settings
    auth = container.authenticator
    if (
        not s.auth.enable_dev_token_endpoint
        or s.auth.mode != "local"
        or s.environment == "production"
        or not isinstance(auth, LocalJWTAuthenticator)
    ):
        raise NotFoundError("Not found")
    token = auth.issue(user_id=body.user_id, tenant_id=body.tenant_id, roles=body.roles, groups=body.groups)
    container.audit.record(
        "auth.dev_token_issued", outcome="success", user=body.user_id, tenant=body.tenant_id
    )
    return TokenResponse(access_token=token, expires_in=s.auth.token_ttl_minutes * 60)
