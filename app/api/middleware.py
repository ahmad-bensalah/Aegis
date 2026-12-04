"""HTTP middleware: request ids, body size limit, rate limit, security headers, access log.

Written as plain ASGI middleware (no BaseHTTPMiddleware) so streaming bodies are counted
as they arrive and an oversized upload is cut off without being read into memory.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import get_logger, request_id_var, tenant_id_var
from app.llmops.latency import latency
from app.llmops.tracing import current_trace_id, span
from app.security.rate_limit import SlidingWindowRateLimiter

log = get_logger("aegis.http")
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9\-]{8,64}$")

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
]
DOC_PATHS = ("/docs", "/redoc", "/openapi.json")


def _header(scope: Scope, name: bytes) -> str | None:
    for k, v in scope.get("headers", []):
        if k == name:
            return v.decode("latin-1")
    return None


async def _send_json(
    send: Send, status: int, body: dict[str, Any], extra: list[tuple[bytes, bytes]] | None = None
) -> None:
    payload = json.dumps(body).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(payload)).encode()),
        *(extra or []),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


class RequestContextMiddleware:
    """Assigns a request id, adds security headers, logs one line per request."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = _header(scope, b"x-request-id")
        request_id = incoming if incoming and _SAFE_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        rid_token = request_id_var.set(request_id)
        tid_token = tenant_id_var.set(None)
        start = time.perf_counter()
        status_holder = {"status": 500}
        path: str = scope.get("path", "")

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode()))
                if (trace_id := current_trace_id()) is not None:
                    headers.append((b"x-trace-id", trace_id.encode()))
                headers.extend(SECURITY_HEADERS)
                if not path.startswith(DOC_PATHS):
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        try:
            with span(f"HTTP {scope.get('method')}", **{"http.route": path, "request_id": request_id}) as s:
                await self.app(scope, receive, send_wrapper)
                s.set_attribute("http.status_code", status_holder["status"])
        finally:
            ms = round((time.perf_counter() - start) * 1000, 2)
            latency.observe("http.request", ms)
            log.info(
                "http_request",
                method=scope.get("method"),
                path=path,
                status=status_holder["status"],
                duration_ms=ms,
            )
            request_id_var.reset(rid_token)
            tenant_id_var.reset(tid_token)


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = _header(scope, b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            await _send_json(
                send, 413, {"error": {"code": "payload_too_large", "message": "Request body is too large"}}
            )
            return

        received = 0
        too_large = False

        async def limited_receive() -> Message:
            nonlocal received, too_large
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    too_large = True
                    return {"type": "http.disconnect"}
            return message

        started = False

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        await self.app(scope, limited_receive, guarded_send)
        if too_large and not started:
            await _send_json(
                send, 413, {"error": {"code": "payload_too_large", "message": "Request body is too large"}}
            )


class RateLimitMiddleware:
    """Per-client limit on /api/ routes. The key is the bearer token hash, or the client IP."""

    def __init__(self, app: ASGIApp, limiter: SlidingWindowRateLimiter):
        self.app = app
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        auth = _header(scope, b"authorization")
        if auth:
            key = "tok:" + hashlib.sha256(auth.encode()).hexdigest()[:32]
        else:
            client = scope.get("client") or ("unknown", 0)
            key = f"ip:{client[0]}"
        allowed, retry_after = self.limiter.check(key)
        if not allowed:
            await _send_json(
                send,
                429,
                {
                    "error": {
                        "code": "rate_limited",
                        "message": "Too many requests",
                        "request_id": request_id_var.get(),
                    }
                },
                extra=[(b"retry-after", str(int(retry_after) + 1).encode())],
            )
            return
        await self.app(scope, receive, send)
