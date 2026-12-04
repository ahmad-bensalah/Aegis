"""Token verification.

Two authenticators share one interface (``verify(token) -> Principal``):

* ``LocalJWTAuthenticator``: HS256 tokens signed with ``AEGIS_AUTH__LOCAL_JWT_SECRET``.
  For local development and tests. It can also issue tokens (scripts/issue_dev_token.py).
* ``EntraIDAuthenticator``: RS256 access tokens from Microsoft Entra ID, checked against
  the tenant's published signing keys (JWKS). Signature, expiry, audience and issuer are
  all verified. Roles come from the app-role claim ``roles``; the tenant from ``tid``.

Identity is taken only from verified claims. Headers such as ``X-Tenant-Id`` are ignored.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterable
from typing import Any, Protocol

import jwt

from app.core.config import AuthSettings
from app.core.exceptions import AuthenticationError, ConfigurationError
from app.security.principal import Principal, Role

_ALLOWED_CLOCK_SKEW_SECONDS = 30

# Entra app roles (defined in the app registration manifest) mapped to Aegis roles.
ENTRA_ROLE_MAP: dict[str, Role] = {
    "Aegis.Viewer": Role.VIEWER,
    "Aegis.Contributor": Role.CONTRIBUTOR,
    "Aegis.Admin": Role.ADMIN,
}


class Authenticator(Protocol):
    def verify(self, token: str) -> Principal: ...


def _parse_roles(raw: Iterable[str]) -> frozenset[Role]:
    roles: set[Role] = set()
    for value in raw:
        if value in ENTRA_ROLE_MAP:
            roles.add(ENTRA_ROLE_MAP[value])
            continue
        try:
            roles.add(Role(value))
        except ValueError:
            continue  # unknown roles are ignored, never mapped to something broader
    return frozenset(roles) or frozenset({Role.VIEWER})


class LocalJWTAuthenticator:
    algorithm = "HS256"

    def __init__(self, settings: AuthSettings):
        if settings.local_jwt_secret is None:
            raise ConfigurationError(
                "AEGIS_AUTH__LOCAL_JWT_SECRET is not set. Generate one with "
                "`python -c \"import secrets; print(secrets.token_urlsafe(48))\"`."
            )
        secret = settings.local_jwt_secret.get_secret_value()
        if len(secret) < 32:
            raise ConfigurationError("AEGIS_AUTH__LOCAL_JWT_SECRET must be at least 32 characters")
        self._secret = secret
        self._issuer = settings.local_issuer
        self._audience = settings.local_audience
        self._ttl = settings.token_ttl_minutes * 60

    def issue(
        self,
        *,
        user_id: str,
        tenant_id: str,
        roles: Iterable[Role | str] = (Role.VIEWER,),
        groups: Iterable[str] = (),
        display_name: str | None = None,
        ttl_seconds: int | None = None,
    ) -> str:
        now = int(time.time())
        payload: dict[str, Any] = {
            "iss": self._issuer,
            "aud": self._audience,
            "sub": user_id,
            "tid": tenant_id,
            "roles": [str(Role(r)) for r in roles],
            "groups": list(groups),
            "iat": now,
            "nbf": now,
            "exp": now + (ttl_seconds or self._ttl),
            "jti": uuid.uuid4().hex,
        }
        if display_name:
            payload["name"] = display_name
        return jwt.encode(payload, self._secret, algorithm=self.algorithm)

    def verify(self, token: str) -> Principal:
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=[self.algorithm],
                audience=self._audience,
                issuer=self._issuer,
                leeway=_ALLOWED_CLOCK_SKEW_SECONDS,
                options={"require": ["exp", "iat", "sub", "tid", "iss", "aud"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationError("Token expired") from exc
        except jwt.PyJWTError as exc:
            raise AuthenticationError("Invalid token") from exc
        return Principal(
            user_id=str(claims["sub"]),
            tenant_id=str(claims["tid"]),
            roles=_parse_roles(claims.get("roles", [])),
            groups=frozenset(str(g) for g in claims.get("groups", [])),
            display_name=claims.get("name"),
            auth_method="local",
        )


class EntraIDAuthenticator:
    """Validates Microsoft Entra ID v2.0 access tokens issued for the Aegis API."""

    def __init__(self, settings: AuthSettings, jwks_client: jwt.PyJWKClient | None = None):
        if not settings.entra_tenant_id or not settings.entra_audience:
            raise ConfigurationError(
                "Entra ID auth needs AEGIS_AUTH__ENTRA_TENANT_ID and AEGIS_AUTH__ENTRA_AUDIENCE"
            )
        tid = settings.entra_tenant_id
        self._audience = settings.entra_audience
        self._issuers = set(settings.entra_allowed_issuers) or {
            f"https://login.microsoftonline.com/{tid}/v2.0",
            f"https://sts.windows.net/{tid}/",
        }
        self._tenant_claim = settings.entra_tenant_claim
        self._jwks = jwks_client or jwt.PyJWKClient(
            f"https://login.microsoftonline.com/{tid}/discovery/v2.0/keys",
            cache_keys=True,
            lifespan=3600,
        )

    def verify(self, token: str) -> Principal:
        try:
            signing_key = self._jwks.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                audience=self._audience,
                leeway=_ALLOWED_CLOCK_SKEW_SECONDS,
                options={"require": ["exp", "iat", "iss", "aud"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationError("Token expired") from exc
        except jwt.PyJWTError as exc:
            raise AuthenticationError("Invalid token") from exc

        if claims.get("iss") not in self._issuers:
            raise AuthenticationError("Untrusted token issuer")
        user_id = claims.get("oid") or claims.get("sub")
        tenant_id = claims.get(self._tenant_claim)
        if not user_id or not tenant_id:
            raise AuthenticationError("Token is missing user or tenant claims")
        return Principal(
            user_id=str(user_id),
            tenant_id=str(tenant_id),
            roles=_parse_roles(claims.get("roles", [])),
            groups=frozenset(str(g) for g in claims.get("groups", [])),
            display_name=claims.get("name") or claims.get("preferred_username"),
            auth_method="entra",
        )


def build_authenticator(settings: AuthSettings) -> Authenticator:
    if settings.mode == "entra":
        return EntraIDAuthenticator(settings)
    return LocalJWTAuthenticator(settings)


def extract_bearer(header_value: str | None) -> str:
    if not header_value:
        raise AuthenticationError("Missing Authorization header")
    scheme, _, token = header_value.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthenticationError("Authorization header must be 'Bearer <token>'")
    return token.strip()
