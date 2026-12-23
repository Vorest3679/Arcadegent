"""HTTP API layer: chat endpoints backed by session runs of the chat runtime."""

from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.agent.runtime.session_state import AgentSessionState, SessionOwnershipError
from app.api.client_identity import SAFE_IDENTIFIER_PATTERN
from app.api.deps import get_container
from app.api.request_ip import extract_source_ip
from app.api.web_tools_scope import chat_tool_scope as _chat_tool_scope
from app.core.container import AppContainer
from app.infra.observability.logger import get_logger, log_ref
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


class ChatIdentityResponse(BaseModel):
    """Confirmation that the browser now holds a signed HttpOnly identity cookie."""

    authenticated: bool = True


class ChatConfigResponse(BaseModel):
    """Server-side optional chat capabilities exposed to the browser."""

    web_fetch_enabled: bool = False
    web_search_enabled: bool = False


class ChatSessionPinRequest(BaseModel):
    """Pin/unpin one history session; `pinned_at` is server-assigned."""

    pinned: bool


def _to_chat_request(request: ChatSubmissionRequest, *, client_id: str) -> ChatRequest:
    payload = request.model_dump(exclude={"disabled_tools"})
    payload["client_id"] = client_id
    return ChatRequest.model_validate(payload)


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


@router.get("/chat/config", response_model=ChatConfigResponse)
async def get_chat_config(container: AppContainer = Depends(get_container)) -> ChatConfigResponse:
    """Tell the browser which optional chat tools are configured server-side."""
    fetch_client = container.web_fetch_client
    search_client = container.web_search_client
    return ChatConfigResponse(
        web_fetch_enabled=bool(fetch_client is not None and fetch_client.enabled),
        web_search_enabled=bool(search_client is not None and search_client.enabled),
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
    _limit_chat(client_id, http_request, container)
    logger.info(
        "api.chat.request session_ref=%s intent=%s page_size=%s message_chars=%s",
        log_ref(scoped_request.session_id),
        scoped_request.intent or "auto",
        scoped_request.page_size,
        len(scoped_request.message),
    )
    try:
        with _chat_tool_scope(
            container,
            client_id=client_id,
            disabled_tools=request.disabled_tools,
        ):
            chat_response, record = await container.chat_runs.run(scoped_request)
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
    _limit_chat(client_id, http_request, container)
    logger.info(
        "api.chat.dispatch session_ref=%s intent=%s page_size=%s message_chars=%s",
        log_ref(scoped_request.session_id),
        scoped_request.intent or "auto",
        scoped_request.page_size,
        len(scoped_request.message),
    )
    try:
        with _chat_tool_scope(
            container,
            client_id=client_id,
            disabled_tools=request.disabled_tools,
        ):
            _normalized, record = await container.chat_runs.dispatch(scoped_request)
    except (SessionError, SessionOwnershipError) as exc:
        raise _http_error(exc) from exc
    return ChatSessionDispatchDto(session_id=record.session_id, run_id=record.run_id, status="running")


@router.post("/chat/sessions/{session_id}/runs/{run_id}/cancel", response_model=ChatSessionDetailDto)
async def cancel_chat_session(
    http_request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    container: AppContainer = Depends(get_container),
) -> ChatSessionDetailDto:
    _limit_sliding(container.session_api_rate_limiter, http_request, container=container)
    client_id = container.client_identity.require_client_id(http_request)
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
) -> list[ChatSessionSummaryDto]:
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
) -> ChatSessionDetailDto:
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


@router.get("/chat/sessions/{session_id}/export")
async def export_chat_session(
    http_request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    export_format: Literal["json", "markdown"] = Query(default="json", alias="format"),
    container: AppContainer = Depends(get_container),
) -> Response:
    """Export one owned session as a JSON snapshot or a Markdown transcript."""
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
) -> ChatSessionSummaryDto:
    """Pin a history session to the top of the list, or clear its pin."""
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
