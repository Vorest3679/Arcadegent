"""Stream API layer: SSE encoding and the run event stream endpoint.

``format_sse`` and ``sse_response`` know nothing about runs or business
events and can serve any async source of StreamEvent/Heartbeat items. Every
frame uses the default ``message`` event name; the business label travels in the
JSON envelope. The endpoint subscribes to one named run of a session; the run
log ends the stream once the run is sealed and every event was delivered.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from time import monotonic

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse

from app.api.client_identity import SAFE_IDENTIFIER_PATTERN
from app.api.deps import get_container
from app.api.request_ip import extract_source_ip
from app.core.container import AppContainer
from app.services.security.rate_limit import SSEConnectionLimitExceeded
from app.session.run_log import Heartbeat, StreamEvent

router = APIRouter(tags=["stream"])

KEEP_ALIVE = ": keep-alive\n\n"


def format_sse(event: StreamEvent) -> str:
    body = json.dumps(event.to_json(), ensure_ascii=False)
    # Tell native EventSource clients a conservative reconnect delay. The web
    # client also applies its own bounded retry policy and replays by event id.
    return f"retry: 1000\nid: {event.id}\nevent: message\ndata: {body}\n\n"


def sse_response(
    source: AsyncIterator[StreamEvent | Heartbeat],
    *,
    request: Request,
    max_duration_seconds: float | None = None,
    on_close: Callable[[], None] | None = None,
) -> StreamingResponse:
    """Encode an async event source as an SSE response; stops when client leaves or TTL expires."""

    async def iterator() -> AsyncIterator[str]:
        deadline = monotonic() + max_duration_seconds if max_duration_seconds else None
        try:
            async for item in source:
                if await request.is_disconnected():
                    return
                if deadline is not None and monotonic() >= deadline:
                    return
                yield KEEP_ALIVE if isinstance(item, Heartbeat) else format_sse(item)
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
            return int(header_value)
        except ValueError:
            return None
    return None


@router.get("/api/stream/{session_id}")
async def stream(
    request: Request,
    session_id: str = Path(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    run_id: str = Query(min_length=1, max_length=64, pattern=SAFE_IDENTIFIER_PATTERN),
    last_event_id: int | None = Query(default=None, ge=0),
    last_event_id_header: str | None = Header(default=None, alias="Last-Event-ID"),
    container: AppContainer = Depends(get_container),
) -> StreamingResponse:
    client_id = container.client_identity.require_client_id(request)
    source_ip = extract_source_ip(request)
    verify_run = getattr(container.session_store, "verify_run_owner", None)
    if callable(verify_run):
        is_owner = await asyncio.to_thread(
            verify_run, session_id, run_id, client_id=client_id
        )
    else:
        averify = getattr(container.session_store, "averify_session_owner", None)
        if callable(averify):
            is_owner = await averify(session_id, client_id=client_id)
        else:
            verify = getattr(container.session_store, "verify_session_owner", None)
            if callable(verify):
                is_owner = await asyncio.to_thread(verify, session_id, client_id=client_id)
            else:
                session = await asyncio.to_thread(
                    container.session_store.get_session, session_id, client_id=client_id
                )
                is_owner = session is not None
    if not is_owner:
        raise HTTPException(status_code=404, detail=f"session '{session_id}' not found")

    run_log = container.run_log
    if not run_log.has_run(session_id, run_id):
        raise HTTPException(status_code=404, detail=f"run '{run_id}' of session '{session_id}' not found")

    try:
        container.sse_guard.acquire(client_id=client_id, source_ip=source_ip)
    except SSEConnectionLimitExceeded as exc:
        raise HTTPException(
            status_code=429,
            detail=exc.detail,
            headers={"Retry-After": "1"},
        ) from exc

    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            container.sse_guard.release(client_id=client_id, source_ip=source_ip)

    try:
        source = run_log.subscribe(
            session_id,
            run_id,
            after_id=_parse_cursor(last_event_id, last_event_id_header),
            heartbeat_seconds=container.settings.sse_keepalive_seconds,
            max_replay_events=container.settings.sse_max_replay_events,
        )
    except Exception:
        release()
        raise
    return sse_response(
        source,
        request=request,
        max_duration_seconds=container.settings.sse_max_duration_seconds,
        on_close=release,
    )
