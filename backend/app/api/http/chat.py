"""HTTP API layer: chat endpoints backed by session runs of the chat runtime."""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.agent.runtime.session_state import (
    AgentSessionState,
    SessionOwnershipError,
    state_to_dict,
)
from app.api.client_identity import SAFE_IDENTIFIER_PATTERN
from app.api.deps import get_container
from app.api.request_ip import extract_source_ip
from app.api.web_tools_scope import chat_tool_scope as _chat_tool_scope
from app.core.container import AppContainer
from app.infra.db.local.run_scoped_session_store import RunScopedSessionStore
from app.infra.observability.logger import get_logger, log_ref
from app.protocol.client_session import (
    CapabilitiesResponse,
    ClientSessionCheckpointDto,
    ClientSessionStateSnapshot,
    SnapshotValidationError,
    validate_snapshot_limits,
)
from app.protocol.image_validation import (
    ALLOWED_IMAGE_MIME_TYPES,
    DEFAULT_IMAGE_MAX_BYTES,
    DEFAULT_IMAGE_MAX_COUNT,
    DEFAULT_IMAGE_MAX_TOTAL_BYTES,
    ImageMimeType,
    ImageValidationError,
    validate_image_limits,
)
from app.protocol.messages import (
    ChatRequest,
    ChatRunDto,
    ChatResponse,
    ChatSessionDetailDto,
    ChatSessionDispatchDto,
    ChatSessionSummaryDto,
)
from app.services.chat.chat_rate_limit import ChatRateLimitExceeded
from app.services.chat.chat_session_detail import normalize_intent
from app.services.chat.chat_session_export import (
    build_session_export,
    render_json_payload,
    render_session_markdown,
)
from app.services.chat.chat_session_summary import summary_record_from_state
from app.services.security.rate_limit import RateLimitExceeded
from app.session.models import (
    RunConflictError,
    RunNotFoundError,
    ServiceDrainingError,
    SessionBusyError,
    SessionError,
)

router = APIRouter(prefix="/api", tags=["chat"])
logger = get_logger(__name__)

CANCEL_REASON = "实时连接中断，当前请求已停止；再次输入会继续使用已保存的上下文。"


class ChatSubmissionRequest(ChatRequest):
    """HTTP chat submission payload; server-verified cookie determines the owner."""

    session_id: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN
    )
    # Kept optional for backward payload compatibility, never trusted for ownership.
    client_id: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN
    )
    # Request-scoped tool disable policy (exact names or wildcards, e.g. "web_fetch", "mcp__*").
    disabled_tools: list[
        Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_*?-]{1,64}$")]
    ] = Field(default_factory=list, max_length=32)
    # Client-storage session snapshot (stripped before creating ChatRequest for the runtime).
    session_snapshot: ClientSessionStateSnapshot | None = None
    base_revision: int = Field(default=0, ge=0)


class ChatIdentityResponse(BaseModel):
    """Confirmation that the browser now holds a signed HttpOnly identity cookie."""

    authenticated: bool = True


class ChatImageConfigResponse(BaseModel):
    """Image upload constraints shared with the browser composer."""

    max_count: int = DEFAULT_IMAGE_MAX_COUNT
    max_bytes: int = DEFAULT_IMAGE_MAX_BYTES
    max_total_bytes: int = DEFAULT_IMAGE_MAX_TOTAL_BYTES
    allowed_mime_types: list[ImageMimeType] = Field(
        default_factory=lambda: list(ALLOWED_IMAGE_MIME_TYPES)
    )
    allow_url: bool = True


class ChatConfigResponse(BaseModel):
    """Server-side optional chat capabilities exposed to the browser."""

    web_fetch_enabled: bool = False
    web_search_enabled: bool = False
    image_input: ChatImageConfigResponse = Field(default_factory=ChatImageConfigResponse)


class ChatSessionPinRequest(BaseModel):
    """Pin/unpin one history session; `pinned_at` is server-assigned."""

    pinned: bool


def _to_chat_request(request: ChatSubmissionRequest, *, client_id: str) -> ChatRequest:
    payload = request.model_dump(
        exclude={"disabled_tools", "session_snapshot", "base_revision"}
    )
    payload["client_id"] = client_id
    return ChatRequest.model_validate(payload)


def _client_storage_404() -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={"code": "session_storage_client"},
    )


def _is_client_storage(container: AppContainer) -> bool:
    return (
        container.session_storage_backend == "client"
        or isinstance(container.session_store, RunScopedSessionStore)
    )


def _prepare_client_snapshot(
    request: ChatSubmissionRequest,
    *,
    scoped_request: ChatRequest,
    client_id: str,
    container: AppContainer,
) -> tuple[AgentSessionState | None, int]:
    """Validate an incoming client session snapshot and return (state, size_bytes)."""
    snapshot = request.session_snapshot
    if snapshot is None:
        return None, 0
    settings = container.settings
    try:
        size_bytes = validate_snapshot_limits(
            snapshot,
            expected_session_id=scoped_request.session_id,
            max_bytes=settings.client_snapshot_max_bytes,
            max_turns=settings.client_snapshot_max_turns,
        )
    except SnapshotValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return snapshot.to_agent_state(client_id=client_id), size_bytes


def _enforce_image_limits(request: ChatRequest, *, container: AppContainer) -> None:
    settings = container.settings
    try:
        validate_image_limits(
            request.images,
            max_count=settings.image_max_count,
            max_bytes=settings.image_max_bytes,
            max_total_bytes=settings.image_max_total_bytes,
        )
    except ImageValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


def _limit_chat(client_id: str, http_request: Request, container: AppContainer) -> None:
    source_ip = extract_source_ip(http_request)
    try:
        container.chat_rate_limiter.acquire(client_id=client_id, source_ip=source_ip)
    except ChatRateLimitExceeded as exc:
        raise HTTPException(
            status_code=429, detail=str(exc), headers={"Retry-After": str(exc.retry_after)}
        ) from exc


def _limit_sliding(
    limiter,
    http_request: Request,
    *,
    container: AppContainer | None = None,
    client_id: str | None = None,
) -> None:
    source_ip = extract_source_ip(http_request)
    resolved_client_id = client_id
    if resolved_client_id is None and container is not None:
        resolved_client_id = container.client_identity.extract_client_id(http_request)
    try:
        if resolved_client_id:
            limiter.acquire(f"client:{resolved_client_id}")
            limiter.acquire(
                f"ip_shared:{source_ip}",
                limit_override=limiter.limit * 5,
            )
        else:
            limiter.acquire(f"ip:{source_ip}")
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=429,
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc


def _http_error(exc: SessionError | SessionOwnershipError) -> HTTPException:
    if isinstance(exc, SessionOwnershipError):
        return HTTPException(status_code=404, detail=f"session '{exc.session_id}' not found")
    if isinstance(exc, (SessionBusyError, RunConflictError)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, RunNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ServiceDrainingError):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=500, detail="session error")


def _live_status(session_id: str, stored_status: str, *, container: AppContainer):
    """Active runs decide the shown status; otherwise the stored label is used."""
    return "running" if container.run_manager.is_active(session_id) else stored_status


def _current_run(session_id: str, *, container: AppContainer) -> ChatRunDto | None:
    record = container.run_manager.current(session_id)
    if record is None:
        return None
    return ChatRunDto(run_id=record.run_id, status=record.status)


def _to_detail(state: AgentSessionState, *, container: AppContainer) -> ChatSessionDetailDto:
    return container.chat_session_detail.project(
        state,
        status=_live_status(state.session_id, state.status, container=container),
        current_run=_current_run(state.session_id, container=container),
    )


@router.get("/capabilities", response_model=CapabilitiesResponse)
async def get_capabilities(
    container: AppContainer = Depends(get_container),
) -> CapabilitiesResponse:
    """Report deployment capabilities so the browser selects the right session repository."""
    settings = container.settings
    storage_mode = container.session_storage_backend
    if storage_mode not in {"client", "memory", "supabase"}:
        storage_mode = "memory"
    return CapabilitiesResponse(
        session_storage=storage_mode,  # type: ignore[arg-type]
        llm_configured=bool(settings.llm_api_key.strip()),
        amap_configured=bool(settings.amap_api_key.strip()),
        legacy_import_available=bool(
            _is_client_storage(container) and container.legacy_session_store is not None
        ),
    )


@router.get("/chat/legacy-sessions", response_model=list[ChatSessionSummaryDto])
async def list_legacy_chat_sessions(
    http_request: Request,
    response: Response,
    limit: int = Query(default=60, ge=1, le=200),
    container: AppContainer = Depends(get_container),
) -> list[ChatSessionSummaryDto]:
    """Read-only list of legacy server-stored sessions owned by this cookie for one-time IndexedDB migration."""
    if not _is_client_storage(container) or container.legacy_session_store is None:
        raise HTTPException(status_code=404, detail="legacy session import is not enabled")
    client_id = container.client_identity.require_client_id(http_request)
    _limit_sliding(container.session_api_rate_limiter, http_request, client_id=client_id)
    legacy_store = container.legacy_session_store
    alist_summaries = getattr(legacy_store, "alist_session_summaries", None)
    if callable(alist_summaries):
        records = await alist_summaries(limit=limit, client_id=client_id)
    else:
        records = await asyncio.to_thread(
            legacy_store.list_session_summaries, limit=limit, client_id=client_id
        )
    response.headers["Cache-Control"] = "no-store"
    return [
        ChatSessionSummaryDto.model_validate(
            {
                **record.model_dump(),
                "intent": normalize_intent(record.intent),
                "status": "completed" if record.status == "running" else record.status,
            }
        )
        for record in records
        if record.turn_count > 0
    ]


@router.get(
    "/chat/legacy-sessions/{session_id}",
    response_model=ClientSessionCheckpointDto,
)
async def get_legacy_chat_session(
    http_request: Request,
    response: Response,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> ClientSessionCheckpointDto:
    """Read-only full snapshot (including inline images) of one legacy session for one-time IndexedDB import."""
    if not _is_client_storage(container) or container.legacy_session_store is None:
        raise HTTPException(status_code=404, detail="legacy session import is not enabled")
    client_id = container.client_identity.require_client_id(http_request)
    _limit_sliding(container.session_api_rate_limiter, http_request, client_id=client_id)
    legacy_store = container.legacy_session_store
    aget_session = getattr(legacy_store, "aget_session", None)
    if callable(aget_session):
        state = await aget_session(session_id, client_id=client_id)
    else:
        state = await asyncio.to_thread(
            legacy_store.get_session, session_id, client_id=client_id
        )
    if state is None:
        raise HTTPException(status_code=404, detail=f"session '{session_id}' not found")
    status_label = "completed" if state.status == "running" else state.status
    if container.arcade_geo_resolver.enabled:
        detail = await asyncio.to_thread(
            container.chat_session_detail.project,
            state,
            status=status_label,
            current_run=None,
        )
    else:
        detail = container.chat_session_detail.project(
            state,
            status=status_label,
            current_run=None,
        )
    summary_record = summary_record_from_state(state)
    summary = ChatSessionSummaryDto.model_validate(
        {
            **summary_record.model_dump(),
            "intent": detail.intent or normalize_intent(summary_record.intent),
            "status": status_label,
        }
    )
    state_payload = state_to_dict(state)
    state_payload["client_id"] = None
    response.headers["Cache-Control"] = "no-store"
    return ClientSessionCheckpointDto(
        session_id=state.session_id,
        run_id="legacy_import",
        revision=1,
        state=state_payload,
        detail=detail,
        summary=summary,
    )


@router.get("/chat/config", response_model=ChatConfigResponse)
async def get_chat_config(container: AppContainer = Depends(get_container)) -> ChatConfigResponse:
    """Tell the browser which optional chat tools are configured server-side."""
    fetch_client = container.web_fetch_client
    search_client = container.web_search_client
    settings = container.settings
    return ChatConfigResponse(
        web_fetch_enabled=bool(fetch_client is not None and fetch_client.enabled),
        web_search_enabled=bool(search_client is not None and search_client.enabled),
        image_input=ChatImageConfigResponse(
            max_count=settings.image_max_count,
            max_bytes=settings.image_max_bytes,
            max_total_bytes=settings.image_max_total_bytes,
            allowed_mime_types=list(ALLOWED_IMAGE_MIME_TYPES),
            allow_url=True,
        ),
    )


@router.post("/chat/identity", response_model=ChatIdentityResponse)
async def issue_chat_identity(
    http_request: Request,
    response: Response,
    container: AppContainer = Depends(get_container),
) -> ChatIdentityResponse:
    """Issue (or retain) a server-signed HttpOnly identity cookie for this browser."""
    _limit_sliding(container.identity_rate_limiter, http_request)
    client_id = container.client_identity.extract_client_id(http_request)
    if client_id is None:
        client_id = container.client_identity.mint_client_id()
    container.client_identity.set_cookie(response, client_id, request=http_request)
    return ChatIdentityResponse(authenticated=True)


@router.post("/chat", response_model=ChatResponse)
async def chat(
    request: ChatSubmissionRequest,
    http_request: Request,
    container: AppContainer = Depends(get_container),
) -> ChatResponse:
    client_id = container.client_identity.require_client_id(http_request)
    scoped_request = _to_chat_request(request, client_id=client_id)
    _enforce_image_limits(scoped_request, container=container)
    snapshot_state, snapshot_bytes = _prepare_client_snapshot(
        request,
        scoped_request=scoped_request,
        client_id=client_id,
        container=container,
    )
    _limit_chat(client_id, http_request, container)
    logger.info(
        "api.chat.request session_ref=%s intent=%s page_size=%s message_chars=%s image_count=%s snapshot_bytes=%s",
        log_ref(scoped_request.session_id or (snapshot_state.session_id if snapshot_state else None)),
        scoped_request.intent or "auto",
        scoped_request.page_size,
        len(scoped_request.message),
        len(scoped_request.images),
        snapshot_bytes,
    )
    try:
        with _chat_tool_scope(
            container,
            client_id=client_id,
            disabled_tools=request.disabled_tools,
        ):
            chat_response, record = await container.chat_runs.run(
                scoped_request,
                session_snapshot=snapshot_state,
                base_revision=request.base_revision,
            )
    except (SessionError, SessionOwnershipError) as exc:
        raise _http_error(exc) from exc
    chat_response = chat_response.model_copy(update={"run_id": record.run_id})
    logger.info(
        "api.chat.response session_ref=%s intent=%s shops=%s",
        log_ref(chat_response.session_id),
        chat_response.intent,
        len(chat_response.shops),
    )
    return chat_response


@router.post(
    "/chat/sessions",
    response_model=ChatSessionDispatchDto,
    status_code=status.HTTP_202_ACCEPTED,
)
async def dispatch_chat_session(
    request: ChatSubmissionRequest,
    http_request: Request,
    container: AppContainer = Depends(get_container),
) -> ChatSessionDispatchDto:
    client_id = container.client_identity.require_client_id(http_request)
    scoped_request = _to_chat_request(request, client_id=client_id)
    _enforce_image_limits(scoped_request, container=container)
    snapshot_state, snapshot_bytes = _prepare_client_snapshot(
        request,
        scoped_request=scoped_request,
        client_id=client_id,
        container=container,
    )
    _limit_chat(client_id, http_request, container)
    logger.info(
        "api.chat.dispatch session_ref=%s intent=%s page_size=%s message_chars=%s image_count=%s snapshot_bytes=%s",
        log_ref(scoped_request.session_id or (snapshot_state.session_id if snapshot_state else None)),
        scoped_request.intent or "auto",
        scoped_request.page_size,
        len(scoped_request.message),
        len(scoped_request.images),
        snapshot_bytes,
    )
    try:
        with _chat_tool_scope(
            container,
            client_id=client_id,
            disabled_tools=request.disabled_tools,
        ):
            _normalized, record = await container.chat_runs.dispatch(
                scoped_request,
                session_snapshot=snapshot_state,
                base_revision=request.base_revision,
            )
    except (SessionError, SessionOwnershipError) as exc:
        raise _http_error(exc) from exc
    return ChatSessionDispatchDto(session_id=record.session_id, run_id=record.run_id, status="running")


@router.get(
    "/chat/sessions/{session_id}/runs/{run_id}/checkpoint",
    response_model=ClientSessionCheckpointDto,
)
async def get_run_checkpoint(
    http_request: Request,
    response: Response,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> ClientSessionCheckpointDto | JSONResponse:
    """Retrieve a finished run's checkpoint in client-storage mode."""
    client_id = container.client_identity.require_client_id(http_request)
    _limit_sliding(container.session_api_rate_limiter, http_request, client_id=client_id)
    if not isinstance(container.session_store, RunScopedSessionStore):
        raise HTTPException(status_code=404, detail="checkpoint endpoint requires client session storage")
    checkpoint = container.session_store.get_checkpoint(
        session_id, run_id, client_id=client_id
    )
    if checkpoint is not None:
        response.headers["Cache-Control"] = "no-store"
        return checkpoint
    # If the caller owns the still-active run, return 409 so refresh recovery
    # knows to reconnect SSE rather than treating the run as lost.
    current = container.run_manager.get_run(session_id, run_id)
    if (
        current is not None
        and not current.is_terminal
        and container.session_store.verify_run_owner(
            session_id, run_id, client_id=client_id
        )
    ):
        return JSONResponse(
            status_code=409,
            content={"code": "run_still_active", "detail": "run is still running"},
            headers={"Cache-Control": "no-store"},
        )
    raise HTTPException(
        status_code=404,
        detail=f"checkpoint for run '{run_id}' of session '{session_id}' not found",
    )


@router.delete(
    "/chat/sessions/{session_id}/runs/{run_id}/checkpoint",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def ack_run_checkpoint(
    http_request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> Response:
    """Acknowledge and delete a retrieved checkpoint in client-storage mode."""
    client_id = container.client_identity.require_client_id(http_request)
    _limit_sliding(container.session_api_rate_limiter, http_request, client_id=client_id)
    if not isinstance(container.session_store, RunScopedSessionStore):
        raise HTTPException(status_code=404, detail="checkpoint endpoint requires client session storage")
    deleted = container.session_store.ack_checkpoint(
        session_id, run_id, client_id=client_id
    )
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"checkpoint for run '{run_id}' of session '{session_id}' not found",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/chat/sessions/{session_id}/runs/{run_id}/cancel", response_model=ChatSessionDetailDto)
async def cancel_chat_session(
    http_request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> ChatSessionDetailDto:
    _limit_sliding(container.session_api_rate_limiter, http_request, container=container)
    client_id = container.client_identity.require_client_id(http_request)
    if isinstance(container.session_store, RunScopedSessionStore):
        if not container.session_store.verify_run_owner(
            session_id, run_id, client_id=client_id
        ):
            raise HTTPException(status_code=404, detail=f"session '{session_id}' not found")
        existing_checkpoint = container.session_store.get_checkpoint(
            session_id, run_id, client_id=client_id
        )
        if existing_checkpoint is not None:
            return existing_checkpoint.detail
        active = container.session_store.get_session(session_id, client_id=client_id)
        if active is None:
            raise HTTPException(status_code=404, detail=f"session '{session_id}' not found")
        try:
            await container.chat_runs.cancel(session_id, run_id=run_id, reason=CANCEL_REASON)
        except SessionError as exc:
            raise _http_error(exc) from exc
        checkpoint = container.session_store.get_checkpoint(
            session_id, run_id, client_id=client_id
        )
        if checkpoint is not None:
            return checkpoint.detail
        return await asyncio.to_thread(_to_detail, active, container=container)

    aget_session = getattr(container.session_store, "aget_session", None)
    if callable(aget_session):
        session = await aget_session(session_id, client_id=client_id)
    else:
        session = await asyncio.to_thread(
            container.session_store.get_session, session_id, client_id=client_id
        )
    if session is None:
        raise HTTPException(status_code=404, detail=f"session '{session_id}' not found")
    try:
        await container.chat_runs.cancel(session_id, run_id=run_id, reason=CANCEL_REASON)
    except SessionError as exc:
        raise _http_error(exc) from exc
    if callable(aget_session):
        updated = await aget_session(session_id, client_id=client_id)
    else:
        updated = await asyncio.to_thread(
            container.session_store.get_session, session_id, client_id=client_id
        )
    # The DTO mapping may geocode rows; keep it off the event loop.
    return await asyncio.to_thread(_to_detail, updated or session, container=container)


@router.get("/chat/sessions", response_model=list[ChatSessionSummaryDto])
async def list_chat_sessions(
    http_request: Request,
    limit: int = Query(default=40, ge=1, le=200),
    container: AppContainer = Depends(get_container),
) -> list[ChatSessionSummaryDto] | JSONResponse:
    if _is_client_storage(container):
        return _client_storage_404()
    client_id = container.client_identity.require_client_id(http_request)
    _limit_sliding(container.session_api_rate_limiter, http_request, client_id=client_id)
    alist_summaries = getattr(container.session_store, "alist_session_summaries", None)
    if callable(alist_summaries):
        records = await alist_summaries(limit=limit, client_id=client_id)
    else:
        records = await asyncio.to_thread(
            container.session_store.list_session_summaries, limit=limit, client_id=client_id
        )
    summaries: list[ChatSessionSummaryDto] = []
    for record in records:
        status_label = _live_status(record.session_id, record.status, container=container)
        if record.turn_count == 0 and status_label != "running":
            continue
        summaries.append(
            ChatSessionSummaryDto.model_validate(
                {**record.model_dump(), "intent": normalize_intent(record.intent), "status": status_label}
            )
        )
    return summaries


@router.get("/chat/sessions/{session_id}", response_model=ChatSessionDetailDto)
async def get_chat_session(
    http_request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> ChatSessionDetailDto | JSONResponse:
    if _is_client_storage(container):
        return _client_storage_404()
    client_id = container.client_identity.require_client_id(http_request)
    _limit_sliding(container.session_api_rate_limiter, http_request, client_id=client_id)
    aget_display = getattr(container.session_store, "aget_session_for_display", None)
    if callable(aget_display):
        session = await aget_display(session_id, client_id=client_id)
    else:
        session = await asyncio.to_thread(
            container.session_store.get_session_for_display, session_id, client_id=client_id
        )
    if session is None:
        raise HTTPException(status_code=404, detail=f"session '{session_id}' not found")
    if container.arcade_geo_resolver.enabled:
        return await asyncio.to_thread(_to_detail, session, container=container)
    return _to_detail(session, container=container)


_REPLAY_DATA_URL_RE = re.compile(
    r"^data:(image/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/=\s]+)$",
    re.IGNORECASE,
)


def _find_session_image_bytes(
    session: AgentSessionState,
    *,
    image_id: str,
) -> tuple[bytes, str] | None:
    """Locate one owned Base64 image by its replay id and decode its binary payload."""
    for turn in session.turns:
        if turn.role != "user" or not isinstance(turn.payload, dict):
            continue
        raw_images = turn.payload.get("images")
        if not isinstance(raw_images, list):
            continue
        for item in raw_images:
            if not isinstance(item, dict) or item.get("id") != image_id:
                continue
            raw_url = item.get("url")
            if not isinstance(raw_url, str):
                return None
            match = _REPLAY_DATA_URL_RE.match(raw_url.strip())
            if match is None:
                return None
            mime = match.group(1).lower()
            try:
                payload = base64.b64decode(re.sub(r"\s+", "", match.group(2)), validate=True)
            except (binascii.Error, ValueError):
                return None
            return (payload, mime) if payload else None
    return None


@router.get("/chat/sessions/{session_id}/images/{image_id}")
async def get_chat_session_image(
    http_request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    image_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> Response:
    """Serve one persisted user image attachment by replay id for the session owner."""
    client_id = container.client_identity.require_client_id(http_request)
    _limit_sliding(container.session_api_rate_limiter, http_request, client_id=client_id)
    aget_session = getattr(container.session_store, "aget_session", None)
    if callable(aget_session):
        session = await aget_session(session_id, client_id=client_id)
    else:
        session = await asyncio.to_thread(
            container.session_store.get_session, session_id, client_id=client_id
        )
    if session is None:
        raise HTTPException(status_code=404, detail=f"image '{image_id}' not found")
    decoded = _find_session_image_bytes(session, image_id=image_id)
    if decoded is None:
        raise HTTPException(status_code=404, detail=f"image '{image_id}' not found")
    payload, mime_type = decoded
    return Response(
        content=payload,
        media_type=mime_type,
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


@router.get("/chat/sessions/{session_id}/export")
async def export_chat_session(
    http_request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    export_format: Literal["json", "markdown"] = Query(default="json", alias="format"),
    container: AppContainer = Depends(get_container),
) -> Response:
    """Export one owned session as a JSON snapshot or a Markdown transcript."""
    if _is_client_storage(container):
        return _client_storage_404()
    client_id = container.client_identity.require_client_id(http_request)
    _limit_sliding(container.session_api_rate_limiter, http_request, client_id=client_id)
    aget_display = getattr(container.session_store, "aget_session_for_display", None)
    if callable(aget_display):
        session = await aget_display(session_id, client_id=client_id)
    else:
        session = await asyncio.to_thread(
            container.session_store.get_session_for_display, session_id, client_id=client_id
        )
    if session is None:
        raise HTTPException(status_code=404, detail=f"session '{session_id}' not found")
    if container.arcade_geo_resolver.enabled:
        detail = await asyncio.to_thread(_to_detail, session, container=container)
    else:
        detail = _to_detail(session, container=container)
    export = build_session_export(session, detail)
    filename = f"arcadegent-session-{session_id}.{'json' if export_format == 'json' else 'md'}"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if export_format == "json":
        return JSONResponse(
            content=render_json_payload(export),
            media_type="application/json",
            headers=headers,
        )
    return Response(
        content=render_session_markdown(export),
        media_type="text/markdown; charset=utf-8",
        headers=headers,
    )


@router.delete("/chat/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat_session(
    http_request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> Response:
    if _is_client_storage(container):
        return _client_storage_404()
    client_id = container.client_identity.require_client_id(http_request)
    _limit_sliding(container.session_api_rate_limiter, http_request, client_id=client_id)
    try:
        deleted = await container.chat_runs.delete_session(session_id, client_id=client_id)
    except (SessionError, SessionOwnershipError) as exc:
        raise _http_error(exc) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"session '{session_id}' not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/chat/sessions/{session_id}/pin", response_model=ChatSessionSummaryDto)
async def pin_chat_session(
    http_request: Request,
    request: ChatSessionPinRequest,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> ChatSessionSummaryDto | JSONResponse:
    """Pin a history session to the top of the list, or clear its pin."""
    if _is_client_storage(container):
        return _client_storage_404()
    client_id = container.client_identity.require_client_id(http_request)
    _limit_sliding(container.session_api_rate_limiter, http_request, client_id=client_id)
    aset_pinned = getattr(container.session_store, "aset_session_pinned", None)
    if callable(aset_pinned):
        record = await aset_pinned(session_id, pinned=request.pinned, client_id=client_id)
    else:
        record = await asyncio.to_thread(
            container.session_store.set_session_pinned,
            session_id,
            pinned=request.pinned,
            client_id=client_id,
        )
    if record is None:
        raise HTTPException(status_code=404, detail=f"session '{session_id}' not found")
    return ChatSessionSummaryDto.model_validate(
        {
            **record.model_dump(),
            "intent": normalize_intent(record.intent),
            "status": _live_status(record.session_id, record.status, container=container),
        }
    )
