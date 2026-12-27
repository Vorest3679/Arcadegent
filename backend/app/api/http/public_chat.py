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
from fastapi.security import HTTPBearer

from app.api.client_identity import SAFE_IDENTIFIER_PATTERN
from app.api.deps import get_container
from app.api.request_ip import extract_source_ip
from app.api.web_tools_scope import public_tool_scope as _public_tool_scope
from app.core.container import AppContainer
from app.infra.observability.logger import get_logger, log_exception_frames
from app.protocol.image_validation import ImageValidationError, validate_image_limits
from app.protocol.public_api import (
    PUBLIC_PROTOCOL_VERSION,
    PublicCancelResponse,
    PublicChatRequest,
    PublicChatResponse,
    PublicErrorDetail,
    PublicErrorResponse,
    PublicSessionResponse,
    PublicStreamEvent,
)
from app.services.chat.chat_public_projection import public_error
from app.services.chat.public_chat_service import (
    PublicRequestIdConflictError,
    PublicSessionNotFoundError,
)
from app.services.security.public_api_auth import (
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

_public_chat_bearer = HTTPBearer(
    scheme_name="DeepSeekBearerAuth",
    description=(
        "Caller-supplied DeepSeek API key (BYOK) passed via "
        "`Authorization: Bearer <deepseek-api-key>`. Required only for `/api/v1/chat*`."
    ),
    auto_error=False,
)

router = APIRouter(
    prefix="/api/v1/chat",
    tags=["public-chat"],
    dependencies=[Depends(_public_chat_bearer)],
)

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
    if isinstance(exc, ImageValidationError):
        code = "payload_too_large" if exc.status_code == 413 else "invalid_request"
        return _error_response(
            exc.status_code,
            code,
            detail=PublicErrorDetail(code=code, message=exc.message),
        )
    return None


_PUBLIC_COMMON_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    401: {"model": PublicErrorResponse, "description": "Missing or invalid DeepSeek API key."},
    422: {"model": PublicErrorResponse, "description": "Invalid request parameters."},
    429: {"model": PublicErrorResponse, "description": "Rate limit or concurrent stream limit exceeded."},
    503: {
        "model": PublicErrorResponse,
        "description": "Public Chat API disabled, upstream unavailable, or service draining.",
    },
}


@router.post(
    "",
    response_model=None,
    summary="Submit a Public Chat API v1 turn",
    description=(
        "Submit a turn using caller-supplied DeepSeek API key (`Authorization: Bearer <key>`). "
        "Returns JSON when `stream=false` (HTTP 200 terminal result or HTTP 202 when synchronous "
        "wait times out while the background run continues), or `text/event-stream` SSE envelopes "
        "when `stream=true`."
    ),
    responses={
        200: {
            "model": PublicChatResponse,
            "description": "Completed/failed/cancelled run JSON, or SSE stream when `stream=true`.",
            "content": {
                "text/event-stream": {
                    "schema": {"type": "string"},
                }
            },
        },
        202: {
            "model": PublicChatResponse,
            "description": "Synchronous wait timed out; background run continues.",
        },
        404: {"model": PublicErrorResponse, "description": "Referenced session not found."},
        409: {
            "model": PublicErrorResponse,
            "description": "Session busy with an active run, or request_id payload conflict.",
        },
        413: {"model": PublicErrorResponse, "description": "Request payload too large."},
        **_PUBLIC_COMMON_ERROR_RESPONSES,
    },
)
async def create_public_chat(
    payload: PublicChatRequest,
    request: Request,
    container: AppContainer = Depends(get_container),
) -> Response:
    source_ip = extract_source_ip(request)
    authorization = request.headers.get("authorization")
    lease = None
    try:
        principal, lease = container.public_api_auth.authenticate_for_chat(authorization)
        _enforce_rate_limits(container, principal=principal, source_ip=source_ip)
        validate_image_limits(
            payload.images,
            max_count=container.settings.image_max_count,
            max_bytes=container.settings.image_max_bytes,
            max_total_bytes=container.settings.image_max_total_bytes,
        )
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


@router.get(
    "/sessions/{session_id}",
    response_model=None,
    summary="Get a Public Chat API v1 session snapshot",
    description=(
        "Retrieve sanitized session history and current/latest run state owned by the caller's "
        "Bearer key."
    ),
    responses={
        200: {"model": PublicSessionResponse, "description": "Sanitized public session snapshot."},
        404: {"model": PublicErrorResponse, "description": "Session not found or not owned by caller."},
        **_PUBLIC_COMMON_ERROR_RESPONSES,
    },
)
async def get_public_session(
    request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str | None = Query(default=None, min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> Response:
    source_ip = extract_source_ip(request)
    authorization = request.headers.get("authorization")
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


@router.get(
    "/sessions/{session_id}/runs/{run_id}/events",
    response_class=StreamingResponse,
    response_model=None,
    summary="Stream or resume Public Chat API v1 run events",
    description=(
        "Subscribe to or resume the `text/event-stream` SSE event log for a run owned by the "
        "caller's Bearer key using `last_event_id` query parameter or `Last-Event-ID` header."
    ),
    responses={
        200: {
            "description": "Server-Sent Events stream of PublicStreamEvent JSON envelopes.",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        },
        404: {"model": PublicErrorResponse, "description": "Session or run event log not found."},
        **_PUBLIC_COMMON_ERROR_RESPONSES,
    },
)
async def stream_public_run_events(
    request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    last_event_id: int | None = Query(default=None, ge=0),
    last_event_id_header: str | None = Header(default=None, alias="Last-Event-ID"),
    container: AppContainer = Depends(get_container),
) -> Response:
    source_ip = extract_source_ip(request)
    authorization = request.headers.get("authorization")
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


@router.post(
    "/sessions/{session_id}/runs/{run_id}/cancel",
    response_model=None,
    summary="Cancel a Public Chat API v1 run",
    description="Idempotently request cancellation of the active run owned by the caller's Bearer key.",
    responses={
        200: {"model": PublicCancelResponse, "description": "Cancellation acknowledgement."},
        404: {"model": PublicErrorResponse, "description": "Session or run not found."},
        409: {"model": PublicErrorResponse, "description": "Target run is not the latest active run."},
        **_PUBLIC_COMMON_ERROR_RESPONSES,
    },
)
async def cancel_public_run(
    request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> Response:
    source_ip = extract_source_ip(request)
    authorization = request.headers.get("authorization")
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
