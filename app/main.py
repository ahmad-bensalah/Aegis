"""FastAPI application factory.

Run locally::

    uvicorn app.main:app --reload            # or: aegis-api
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.middleware import BodySizeLimitMiddleware, RateLimitMiddleware, RequestContextMiddleware
from app.api.routes import agents, auth, documents, evaluation, health, llmops, rag
from app.core.config import Settings, get_settings
from app.core.container import Container, build_container
from app.core.exceptions import AegisError
from app.core.logging import configure_logging, get_logger, request_id_var
from app.llmops.tracing import configure_tracing

log = get_logger("aegis.app")

DESCRIPTION = """
Aegis is a multi-tenant agentic RAG service.

* Authenticate with `Authorization: Bearer <token>` (local dev JWT or Microsoft Entra ID).
* Every read is limited to the caller's tenant and document permissions.
* Answers cite their sources; when evidence is weak, the service says so instead of guessing.
"""


def _error(status: int, code: str, message: str, details: dict | None = None) -> JSONResponse:
    body: dict = {"error": {"code": code, "message": message, "request_id": request_id_var.get()}}
    if details:
        body["error"]["details"] = details
    return JSONResponse(body, status_code=status)


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AegisError)
    async def aegis_error(_: Request, exc: AegisError) -> JSONResponse:
        if exc.status_code >= 500:
            log.warning("request_failed", code=exc.code, error_type=type(exc).__name__)
        headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
        response = _error(exc.status_code, exc.code, exc.message, exc.details or None)
        if headers:
            response.headers.update(headers)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Only locations and messages: never echo submitted values back.
        problems = [
            {"loc": [str(p) for p in e.get("loc", [])], "msg": e.get("msg", "invalid")}
            for e in exc.errors()[:20]
        ]
        return _error(422, "validation_error", "Request validation failed", {"problems": problems})

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_error", error_type=type(exc).__name__)
        return _error(500, "internal_error", "Internal error")


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    settings = settings or (container.settings if container else get_settings())
    configure_logging(settings.observability.log_level, settings.observability.log_json)
    configure_tracing(settings.observability)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if getattr(app.state, "container", None) is None:
            app.state.container = build_container(settings)
        c: Container = app.state.container
        log.info(
            "aegis_started",
            environment=settings.environment,
            auth_mode=settings.auth.mode,
            vector_store=c.store.name,
            llm=c.llm.model if c.llm else "none (extractive mode)",
            embeddings=c.embeddings.name,
        )
        yield
        log.info("aegis_stopped")

    app = FastAPI(
        title="Aegis API",
        version="0.1.0",
        description=DESCRIPTION,
        lifespan=lifespan,
        docs_url="/docs" if settings.environment != "production" else None,
        redoc_url=None,
    )
    if container is not None:
        app.state.container = container

    _install_error_handlers(app)
    for router in (
        health.router,
        auth.router,
        documents.router,
        rag.router,
        agents.router,
        evaluation.router,
        llmops.router,
    ):
        app.include_router(router)

    # Order: the last added runs first. Request context wraps everything.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.security.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    )
    limiter_source = container.rate_limiter if container else None
    if limiter_source is None:
        from app.security.rate_limit import SlidingWindowRateLimiter

        limiter_source = SlidingWindowRateLimiter(settings.security.rate_limit_per_minute)
    app.add_middleware(RateLimitMiddleware, limiter=limiter_source)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.security.max_request_mb * 1024 * 1024)
    app.add_middleware(RequestContextMiddleware)
    return app


def _lazy_app() -> FastAPI:
    return create_app()


app = _lazy_app()


def run() -> None:
    import uvicorn

    s = get_settings()
    host = "0.0.0.0" if s.environment == "production" else "127.0.0.1"  # noqa: S104  # nosec B104 - containers need 0.0.0.0
    uvicorn.run("app.main:app", host=host, port=8000, proxy_headers=True)
