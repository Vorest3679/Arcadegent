"""HTTP and SSE endpoints for Public Chat API v1 (``/api/v1/chat``).

Authentication uses the caller's own DeepSeek API key via
``Authorization: Bearer <key>`` only (never cookies or query parameters). All
error responses use the stable ``PublicErrorResponse`` contract and set
``Cache-Control: no-store``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
import json
from time import monotonic

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.agent.tools.permission import is_tool_disabled
from app.agent.tools.spec import tool_run_scope
from app.api.client_identity import SAFE_IDENTIFIER_PATTERN
from app.api.deps import get_container
from app.api.request_ip import extract_source_ip
from app.core.container import AppContainer
from app.domain.web_fetch.tools import (
    GuardedWebFetchClient,
    WebFetchClient,
    WebFetchConfig,
)
from app.infra.observability.logger import get_logger, log_exception_frames
from app.protocol.public_api import (
    PUBLIC_PROTOCOL_VERSION,
    PublicChatRequest,
    PublicErrorDetail,
    PublicErrorResponse,
    PublicStreamEvent,
)
from app.services.chat.chat_public_projection import public_error
from app.services.chat.public_chat_service import (
    PublicRequestIdConflictError,
    PublicSessionNotFoundError,
)
from app.services.security.public_api_auth import (
    DEEPSEEK_PUBLIC_BASE_URL,
    ApiKeyLease,
    InvalidPublicApiKeyError,
    PublicApiDisabledError,
    PublicApiUpstreamUnavailableError,
)
from app.services.security.rate_limit import RateLimitExceeded, SSEConnectionLimitExceeded
from app.session.models import (
    RunConflictError,
    RunNotFoundError,
    ServiceDrainingError,
    SessionBusyError,
)
from app.session.run_log import Heartbeat

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/chat", tags=["public-chat"])

_KEEP_ALIVE = ": keep-alive\n\n"
_NO_STORE_HEADERS = {"Cache-Control": "no-store"}


def _error_response(
    status_code: int,
    code: str,
    *,
    retry_after_seconds: int | None = None,
    detail: PublicErrorDetail | None = None,
    extra_headers: dict[str, str] | None = None,
) -> JSONResponse:
    err = detail or public_error(code, retry_after_seconds=retry_after_seconds)
    headers = dict(_NO_STORE_HEADERS)
    if retry_after_seconds is not None:
        headers["Retry-After"] = str(retry_after_seconds)
    if status_code == 401:
        headers.setdefault("WWW-Authenticate", "Bearer")
    if extra_headers:
        headers.update(extra_headers)
    body = PublicErrorResponse(protocol_version=PUBLIC_PROTOCOL_VERSION, error=err)
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(mode="json", exclude_none=True),
        headers=headers,
    )


def _format_public_sse(event_id: int, event: PublicStreamEvent) -> str:
    body = json.dumps(event.model_dump(mode="json"), ensure_ascii=False)
    return f"retry: 1000\nid: {event_id}\nevent: message\ndata: {body}\n\n"


def _public_sse_response(
    source: AsyncIterator[tuple[int, PublicStreamEvent] | Heartbeat],
    *,
    request: Request,
    max_duration_seconds: float | None = None,
    on_close: Callable[[], None] | None = None,
) -> StreamingResponse:
    async def iterator() -> AsyncIterator[str]:
        deadline = monotonic() + max_duration_seconds if max_duration_seconds else None
        try:
            async for item in source:
                if await request.is_disconnected():
                    return
                if deadline is not None and monotonic() >= deadline:
                    return
                if isinstance(item, Heartbeat):
                    yield _KEEP_ALIVE
                else:
                    event_id, event = item
                    yield _format_public_sse(event_id, event)
        finally:
            if on_close is not None:
                on_close()

    return StreamingResponse(
        iterator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _parse_cursor(query_value: int | None, header_value: str | None) -> int | None:
    if query_value is not None:
        return query_value
    if isinstance(header_value, str):
        try:
            parsed = int(header_value.strip())
            return parsed if parsed >= 0 else None
        except ValueError:
            return None
    return None


def _public_tool_scope(
    container: AppContainer,
    *,
    principal: str,
    lease: ApiKeyLease,
    disabled_tools: list[str],
):
    """Apply caller ``disabled_tools`` and isolate ``web_fetch`` to the caller's BYOK lease."""
    disabled = frozenset(disabled_tools)
    plugin_installed = "web_fetch" in container.plugin_set.tool_providers
    if not plugin_installed or is_tool_disabled("web_fetch", disabled):
        return tool_run_scope(
            services={"web_fetch_client": None},
            disabled_tools=disabled,
        )
    wf_config = container.web_fetch_config
    byok_client = WebFetchClient(
        WebFetchConfig(
            api_key="",
            base_url=DEEPSEEK_PUBLIC_BASE_URL,
            timeout_seconds=(
                wf_config.timeout_seconds
                if wf_config is not None
                else container.settings.web_fetch_timeout_seconds
            ),
            max_content_chars=(
                wf_config.max_content_chars
                if wf_config is not None
                else container.settings.web_fetch_max_content_chars
            ),
            max_title_chars=(
                wf_config.max_title_chars
                if wf_config is not None
                else container.settings.web_fetch_max_title_chars
            ),
            max_response_bytes=(
                wf_config.max_response_bytes
                if wf_config is not None
                else container.settings.web_fetch_max_response_bytes
            ),
        ),
        api_key_provider=lease.get_secret_or_none,
        pool_connections=False,
    )

    def rate_check(key: str) -> int | None:
        try:
            container.web_fetch_rate_limiter.acquire(key)
        except RateLimitExceeded as exc:
            return exc.retry_after
        return None

    guarded = GuardedWebFetchClient(
        byok_client,
        max_calls=(
            wf_config.max_calls_per_run
            if wf_config is not None
            else container.settings.web_fetch_max_calls_per_run
        ),
        rate_limit_check=rate_check,
        rate_limit_key=principal,
    )
    return tool_run_scope(
        services={"web_fetch_client": guarded},
        disabled_tools=disabled,
    )


def _enforce_rate_limits(
    container: AppContainer,
    *,
    principal: str,
    source_ip: str,
) -> None:
    # Enforce IP quota first so random invalid keys from one IP cannot spam
    # upstream preflight, then enforce per-principal quota across IPs.
    container.public_api_ip_rate_limiter.acquire(source_ip)
    container.public_api_principal_rate_limiter.acquire(principal)


def _map_known_exception(exc: Exception) -> JSONResponse | None:
    if isinstance(exc, PublicApiDisabledError):
        return _error_response(503, "public_api_disabled")
    if isinstance(exc, InvalidPublicApiKeyError):
        return _error_response(401, "invalid_api_key")
    if isinstance(exc, PublicApiUpstreamUnavailableError):
        return _error_response(503, "upstream_unavailable")
    if isinstance(exc, RateLimitExceeded):
        return _error_response(429, "rate_limited", retry_after_seconds=exc.retry_after)
    if isinstance(exc, SSEConnectionLimitExceeded):
        return _error_response(429, "stream_limit_exceeded")
    if isinstance(exc, PublicSessionNotFoundError):
        return _error_response(404, "session_not_found")
    if isinstance(exc, RunNotFoundError):
        return _error_response(404, "run_not_found")
    if isinstance(exc, SessionBusyError):
        return _error_response(409, "session_busy")
    if isinstance(exc, RunConflictError):
        return _error_response(409, "run_conflict")
    if isinstance(exc, PublicRequestIdConflictError):
        return _error_response(409, "request_id_conflict")
    if isinstance(exc, ServiceDrainingError):
        return _error_response(503, "service_draining")
    return None


@router.post("", response_model=None)
async def create_public_chat(
    payload: PublicChatRequest,
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
    container: AppContainer = Depends(get_container),
) -> Response:
    source_ip = extract_source_ip(request)
    lease = None
    try:
        principal, lease = container.public_api_auth.authenticate_for_chat(authorization)
        _enforce_rate_limits(container, principal=principal, source_ip=source_ip)
        await container.public_api_auth.verify_lease(principal, lease)

        if payload.stream:
            container.public_api_sse_guard.acquire(client_id=principal, source_ip=source_ip)
            released = False

            def release_guard() -> None:
                nonlocal released
                if not released:
                    released = True
                    container.public_api_sse_guard.release(client_id=principal, source_ip=source_ip)

            try:
                active_lease = lease
                with _public_tool_scope(
                    container,
                    principal=principal,
                    lease=active_lease,
                    disabled_tools=payload.disabled_tools,
                ):
                    session_id, run_id, _ = await container.public_chat_service.submit(
                        principal=principal,
                        lease=active_lease,
                        request=payload,
                    )
                lease = None  # Ownership transferred to the background run.
                source = container.public_chat_service.subscribe_public_events(
                    principal=principal,
                    session_id=session_id,
                    run_id=run_id,
                )
            except Exception:
                release_guard()
                raise

            return _public_sse_response(
                source,
                request=request,
                max_duration_seconds=container.settings.sse_max_duration_seconds,
                on_close=release_guard,
            )

        active_lease = lease
        lease = None  # execute_sync owns revocation on all paths.
        with _public_tool_scope(
            container,
            principal=principal,
            lease=active_lease,
            disabled_tools=payload.disabled_tools,
        ):
            http_status, result = await container.public_chat_service.execute_sync(
                principal=principal,
                lease=active_lease,
                request=payload,
            )
        if http_status == 401 and result.error is not None:
            return _error_response(401, result.error.code, detail=result.error)
        return JSONResponse(
            status_code=http_status,
            content=result.model_dump(mode="json"),
            headers=_NO_STORE_HEADERS,
        )
    except Exception as exc:
        if lease is not None:
            lease.revoke()
        mapped = _map_known_exception(exc)
        if mapped is not None:
            return mapped
        logger.error(
            "public_chat.create_failed exception_type=%s app_frames=%s",
            type(exc).__name__,
            log_exception_frames(exc),
        )
        return _error_response(500, "public_api_error")


@router.get("/sessions/{session_id}", response_model=None)
async def get_public_session(
    request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str | None = Query(default=None, min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    authorization: str | None = Header(default=None, alias="Authorization"),
    container: AppContainer = Depends(get_container),
) -> Response:
    source_ip = extract_source_ip(request)
    try:
        principal = container.public_api_auth.authenticate_read(authorization)
        _enforce_rate_limits(container, principal=principal, source_ip=source_ip)
        snapshot = await container.public_chat_service.get_session_snapshot(
            principal=principal,
            session_id=session_id,
            run_id=run_id,
        )
        return JSONResponse(
            status_code=200,
            content=snapshot.model_dump(mode="json"),
            headers=_NO_STORE_HEADERS,
        )
    except Exception as exc:
        mapped = _map_known_exception(exc)
        if mapped is not None:
            return mapped
        logger.error(
            "public_chat.session_failed exception_type=%s app_frames=%s",
            type(exc).__name__,
            log_exception_frames(exc),
        )
        return _error_response(500, "public_api_error")


@router.get("/sessions/{session_id}/runs/{run_id}/events", response_model=None)
async def stream_public_run_events(
    request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    last_event_id: int | None = Query(default=None, ge=0),
    last_event_id_header: str | None = Header(default=None, alias="Last-Event-ID"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    container: AppContainer = Depends(get_container),
) -> Response:
    source_ip = extract_source_ip(request)
    try:
        principal = container.public_api_auth.authenticate_read(authorization)
        _enforce_rate_limits(container, principal=principal, source_ip=source_ip)
        await container.public_chat_service.verify_session_owner(
            principal=principal,
            session_id=session_id,
        )
        if not container.public_chat_service.has_owned_run_stream(session_id, run_id):
            return _error_response(404, "run_not_found")

        container.public_api_sse_guard.acquire(client_id=principal, source_ip=source_ip)
        released = False

        def release_guard() -> None:
            nonlocal released
            if not released:
                released = True
                container.public_api_sse_guard.release(client_id=principal, source_ip=source_ip)

        try:
            source = container.public_chat_service.subscribe_public_events(
                principal=principal,
                session_id=session_id,
                run_id=run_id,
                after_id=_parse_cursor(last_event_id, last_event_id_header),
            )
        except Exception:
            release_guard()
            raise

        return _public_sse_response(
            source,
            request=request,
            max_duration_seconds=container.settings.sse_max_duration_seconds,
            on_close=release_guard,
        )
    except Exception as exc:
        mapped = _map_known_exception(exc)
        if mapped is not None:
            return mapped
        logger.error(
            "public_chat.events_failed exception_type=%s app_frames=%s",
            type(exc).__name__,
            log_exception_frames(exc),
        )
        return _error_response(500, "public_api_error")


@router.post("/sessions/{session_id}/runs/{run_id}/cancel", response_model=None)
async def cancel_public_run(
    request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    authorization: str | None = Header(default=None, alias="Authorization"),
    container: AppContainer = Depends(get_container),
) -> Response:
    source_ip = extract_source_ip(request)
    try:
        principal = container.public_api_auth.authenticate_read(authorization)
        _enforce_rate_limits(container, principal=principal, source_ip=source_ip)
        cancelled = await container.public_chat_service.cancel_run(
            principal=principal,
            session_id=session_id,
            run_id=run_id,
        )
        return JSONResponse(
            status_code=200,
            content=cancelled.model_dump(mode="json"),
            headers=_NO_STORE_HEADERS,
        )
    except Exception as exc:
        mapped = _map_known_exception(exc)
        if mapped is not None:
            return mapped
        logger.error(
            "public_chat.cancel_failed exception_type=%s app_frames=%s",
            type(exc).__name__,
            log_exception_frames(exc),
        )
        return _error_response(500, "public_api_error")
