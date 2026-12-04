"""Error types and the HTTP error format.

Every error the API returns has the same shape::

    {"error": {"code": "forbidden", "message": "...", "request_id": "..."}}

Internal details (stack traces, SQL, provider responses) never reach the client.
"""

from __future__ import annotations

from typing import Any


class AegisError(Exception):
    """Base class. ``code`` is stable and safe to show; ``message`` must be too."""

    status_code = 500
    code = "internal_error"

    def __init__(self, message: str = "Internal error", *, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ConfigurationError(AegisError):
    status_code = 503
    code = "configuration_error"


class ValidationFailed(AegisError):
    status_code = 422
    code = "validation_error"


class AuthenticationError(AegisError):
    status_code = 401
    code = "unauthenticated"


class AuthorizationError(AegisError):
    status_code = 403
    code = "forbidden"


class NotFoundError(AegisError):
    status_code = 404
    code = "not_found"


class ConflictError(AegisError):
    status_code = 409
    code = "conflict"


class PayloadTooLarge(AegisError):
    status_code = 413
    code = "payload_too_large"


class UnsupportedMediaType(AegisError):
    status_code = 415
    code = "unsupported_media_type"


class RateLimited(AegisError):
    status_code = 429
    code = "rate_limited"


class PromptInjectionDetected(AegisError):
    status_code = 400
    code = "prompt_injection_detected"


class ProviderError(AegisError):
    """An upstream model or search service failed."""

    status_code = 502
    code = "provider_error"


class ToolExecutionError(AegisError):
    status_code = 500
    code = "tool_error"


class AgentLimitExceeded(AegisError):
    status_code = 429
    code = "agent_limit_exceeded"
