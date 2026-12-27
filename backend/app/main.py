"""FastAPI entrypoint: wires config, container, routes, and lifecycle hooks."""

from __future__ import annotations

from contextlib import asynccontextmanager
from time import perf_counter
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.http.arcades import router as arcades_router
from app.api.http.chat import router as chat_router
from app.api.http.health import router as health_router
from app.api.http.location import router as location_router
from app.api.http.public_chat import router as public_chat_router
from app.api.http.public_discovery import router as public_discovery_router
from app.api.http.regions import router as regions_router
from app.api.http.speech import router as speech_router
from app.api.stream.sse import router as sse_router
from app.core.config import Settings
from app.core.container import build_container
from app.core.lifecycle import on_shutdown, on_startup
from app.infra.db.errors import ArcadeRepositoryUnavailableError
from app.infra.observability.logger import get_logger, setup_logging

access_logger = get_logger("app.access")
logger = get_logger(__name__)

_SPEECH_UPLOAD_PATH = "/api/speech/transcriptions"
_CHAT_BODY_LIMIT_PATHS: tuple[str, ...] = (
    "/api/chat",
    "/api/chat/sessions",
    "/api/v1/chat",
)


def _body_too_large_response(path: str) -> JSONResponse:
    if path.startswith("/api/v1/chat"):
        return JSONResponse(
            status_code=413,
            content={
                "protocol_version": 1,
                "error": {
                    "code": "payload_too_large",
                    "message": "请求内容过大，请精简或压缩图片后重试。",
                },
            },
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(
        status_code=413,
        content={"detail": "请求内容过大，请精简后重试。"},
    )


class BodySizeLimitMiddleware:
    """Pure ASGI body size guard so streaming/SSE responses are never buffered."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_bytes: int,
        path_limits: dict[str, int] | None = None,
    ) -> None:
        self._app = app
        self._max_bytes = max_bytes
        self._path_limits = dict(path_limits or {})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        method = scope.get("method", "GET").upper()
        path = scope.get("path", "")
        if method not in {"POST", "PUT", "PATCH"} or path == _SPEECH_UPLOAD_PATH:
            await self._app(scope, receive, send)
            return

        limit_bytes = self._path_limits.get(path, self._max_bytes)

        headers = dict(scope.get("headers") or ())
        raw_length = headers.get(b"content-length")
        if raw_length is not None:
            try:
                declared = int(raw_length.decode("ascii"))
            except (UnicodeDecodeError, ValueError):
                declared = -1
            if declared < 0 or declared > limit_bytes:
                response = _body_too_large_response(path)
                await response(scope, receive, send)
                return

        received = 0
        response_started = False
        body_exceeded = False
        override_sent = False

        async def bounded_receive() -> Message:
            nonlocal received, body_exceeded
            message = await receive()
            if message.get("type") == "http.request":
                body = message.get("body") or b""
                received += len(body)
                if received > limit_bytes:
                    body_exceeded = True
                    raise HTTPException(
                        status_code=413,
                        detail="请求内容过大，请精简后重试。",
                    )
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal response_started, override_sent
            if body_exceeded and not response_started:
                # Replace FastAPI's default HTTPException rendering so chunked
                # 413 responses follow the same path-specific contract (e.g.
                # PublicErrorResponse on /api/v1/chat) as Content-Length checks.
                if not override_sent:
                    override_sent = True
                    response = _body_too_large_response(path)
                    await response(scope, receive, send)
                return
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self._app(scope, bounded_receive, tracking_send)
        except HTTPException as exc:
            if not response_started and not override_sent:
                response = (
                    _body_too_large_response(path)
                    if exc.status_code == 413
                    else JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
                )
                await response(scope, receive, send)
            else:
                raise


def _sanitize_validation_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip raw input values so non-JSON floats (Infinity/NaN) never crash 422 rendering."""
    sanitized: list[dict[str, Any]] = []
    for err in errors:
        entry: dict[str, Any] = {
            "type": str(err.get("type", "validation_error")),
            "loc": list(err.get("loc", ())),
            "msg": str(err.get("msg", "Invalid value")),
        }
        sanitized.append(entry)
    return sanitized


# 装配应用：配置、日志、依赖容器、生命周期、路由
def create_app() -> FastAPI:
    settings = Settings.from_env()
    setup_logging(settings.log_level)

    cors_origins = [
        origin.strip() for origin in settings.cors_allow_origins.split(",") if origin.strip()
    ]
    if "*" in cors_origins:
        raise ValueError(
            "cors_wildcard_disallowed_with_credentials: set explicit origins in CORS_ALLOW_ORIGINS"
        )

    container = build_container(settings)
    is_dev_env = settings.env.strip().lower() in {"dev", "development", "local"}
    if container.client_identity.ephemeral_secret and (
        not is_dev_env or container.session_storage_backend == "supabase"
    ):
        logger.warning(
            "SESSION_TOKEN_SECRET is not set; using an ephemeral process secret "
            "(client cookies will invalidate on restart)."
        )

    docs_enabled = settings.enable_api_docs if settings.enable_api_docs is not None else is_dev_env

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await on_startup(container)
        try:
            yield
        finally:
            await on_shutdown(container)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.settings = settings
    app.state.container = container

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        if request.url.path.startswith("/api/v1/chat"):
            return JSONResponse(
                status_code=422,
                content={
                    "protocol_version": 1,
                    "error": {
                        "code": "invalid_request",
                        "message": "请求参数不合法。",
                    },
                },
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            status_code=422,
            content={"detail": _sanitize_validation_errors(list(exc.errors()))},
        )

    @app.exception_handler(ArcadeRepositoryUnavailableError)
    async def arcade_store_unavailable_handler(
        request: Request, exc: ArcadeRepositoryUnavailableError
    ) -> JSONResponse:
        route = request.scope.get("route")
        logger.warning(
            "arcade_store.unavailable path=%s code=%s timeout=%s",
            getattr(route, "path", "<unmatched>"),
            exc.code,
            exc.is_timeout,
        )
        detail = (
            "机厅数据查询超时，请稍后重试。"
            if exc.is_timeout
            else "机厅数据服务暂时不可用，请稍后重试。"
        )
        return JSONResponse(
            status_code=503,
            content={
                "detail": detail,
                "code": exc.code,
                "retryable": True,
            },
            headers={
                "Retry-After": str(exc.retry_after_seconds),
                "Cache-Control": "no-store",
            },
        )

    chat_body_limit = settings.effective_chat_max_request_body_bytes
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_request_body_bytes,
        path_limits={path: chat_body_limit for path in _CHAT_BODY_LIMIT_PATHS},
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "Last-Event-ID"],
    )
    logger.info(
        "CORS configured: origin_count=%s arcade_data_source=%s session_storage=%s supabase_configured=%s",
        len(cors_origins),
        settings.arcade_data_source,
        container.session_storage_backend,
        bool(settings.supabase_url),
    )

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        start = perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = (perf_counter() - start) * 1000
            route = request.scope.get("route")
            path = getattr(route, "path", "<unmatched>")
            access_logger.info(
                '"%s %s" %s %.2fms',
                request.method if request.method in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"} else "OTHER",
                path,
                status_code,
                duration_ms,
            )

    app.include_router(health_router)
    app.include_router(arcades_router)
    app.include_router(location_router)
    app.include_router(regions_router)
    app.include_router(chat_router)
    app.include_router(public_chat_router)
    app.include_router(public_discovery_router)
    app.include_router(speech_router)
    app.include_router(sse_router)

    return app


app = create_app()
