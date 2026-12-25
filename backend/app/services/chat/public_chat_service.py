"""Application service for Public Chat API v1.

Coordinates caller-supplied DeepSeek API key relay (via per-run ephemeral
``ProviderAdapter`` + ``ApiKeyLease``), session-scoped ``request_id``
idempotency, synchronous run waiting, public SSE stream projection, session
snapshot projection, and cancellation.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field, replace
import hashlib
import json
from typing import Any

from app.agent.llm.llm_config import LLMConfig
from app.agent.llm.provider_adapter import (
    DEFAULT_FALLBACK_CONTEXT_WINDOW_TOKENS,
    ModelResponse,
    ProviderAdapter,
)
from app.agent.runtime.events import current_run_events
from app.agent.runtime.session_state import AgentSessionState, SessionOwnershipError
from app.infra.db.protocols import SessionStateRepository
from app.protocol.messages import ChatRequest, ChatRunDto, ChatSessionStatusType
from app.protocol.public_api import (
    PUBLIC_PROTOCOL_VERSION,
    PublicCancelResponse,
    PublicChatRequest,
    PublicChatResponse,
    PublicSessionResponse,
    PublicStreamEvent,
    PublicUsageDto,
)
from app.services.chat.chat_public_projection import (
    PUBLIC_USAGE_INTERNAL_EVENT,
    extract_http_status_code,
    project_public_result,
    project_public_session_detail,
    project_stream_event,
    project_usage_dict,
)
from app.services.chat.chat_run_service import ChatRunService
from app.services.chat.chat_session_detail import ChatSessionDetailService
from app.services.security.public_api_auth import (
    DEEPSEEK_PUBLIC_BASE_URL,
    DEEPSEEK_PUBLIC_MODEL,
    ApiKeyLease,
    PublicApiAuthService,
)
from app.session.models import TERMINAL, RunNotFoundError, RunRecord, RunStatus, utc_now_iso
from app.session.run_log import Heartbeat, RunLog
from app.session.runs import RunManager

_MAX_RUN_META_ENTRIES = 2048
_MAX_IDEMPOTENCY_ENTRIES = 4096

ProviderFactory = Callable[
    [ApiKeyLease, bool, Callable[[ModelResponse], None]],
    ProviderAdapter,
]


class PublicSessionNotFoundError(Exception):
    """Raised when a session does not exist or belongs to another principal."""


class PublicRequestIdConflictError(Exception):
    """Raised when ``request_id`` is reused with a different request payload."""


@dataclass
class _RunMeta:
    principal: str
    session_id: str
    run_id: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_hit_tokens: int = 0
    calls: int = 0
    last_model_error: dict[str, Any] | None = None
    reply_source: str | None = None
    baseline_usage: dict[str, int] = field(default_factory=dict)

    def record_response(self, response: ModelResponse) -> PublicUsageDto:
        self.calls += 1
        usage = response.usage if isinstance(response.usage, dict) else {}
        prompt = _nonneg_int(usage.get("input_tokens", usage.get("prompt_tokens")))
        completion = _nonneg_int(usage.get("output_tokens", usage.get("completion_tokens")))
        total = _nonneg_int(usage.get("total_tokens"))
        if total == 0 and (prompt > 0 or completion > 0):
            total = prompt + completion
        cache_hit = _nonneg_int(usage.get("cached_input_tokens", usage.get("prompt_cache_hit_tokens")))
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.total_tokens += total
        self.cache_hit_tokens += cache_hit
        if isinstance(response.error, dict) and response.error:
            self.last_model_error = dict(response.error)
        return self.to_usage_dto()

    def to_usage_dto(self) -> PublicUsageDto:
        return PublicUsageDto(
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            total_tokens=self.total_tokens,
            cache_hit_tokens=self.cache_hit_tokens,
            calls=self.calls,
        )


@dataclass(frozen=True)
class _IdempotencyEntry:
    fingerprint: str
    session_id: str
    run_id: str


def _nonneg_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)) and value >= 0:
        return int(value)
    return 0


def _request_fingerprint(request: PublicChatRequest) -> str:
    payload = request.model_dump(mode="json", exclude={"protocol_version", "request_id", "stream"})
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _extract_usage_totals(state: AgentSessionState | None) -> dict[str, int]:
    if state is None or not isinstance(state.working_memory, dict):
        return {}
    totals = state.working_memory.get("usage_totals")
    if not isinstance(totals, dict):
        return {}
    return {
        "prompt_tokens": _nonneg_int(totals.get("input_tokens")),
        "completion_tokens": _nonneg_int(totals.get("output_tokens")),
        "cache_hit_tokens": _nonneg_int(totals.get("cached_input_tokens")),
        "calls": _nonneg_int(totals.get("calls")),
    }


def _session_status_from(state: AgentSessionState, run: RunRecord | None) -> ChatSessionStatusType:
    if run is not None and not run.is_terminal:
        return "running"
    if state.status in {"idle", "running", "completed", "failed"}:
        return state.status  # type: ignore[return-value]
    return "idle"


class PublicChatService:
    """Orchestrate Public Chat API v1 submissions, sync waits, SSE streams, and queries."""

    def __init__(
        self,
        *,
        auth: PublicApiAuthService,
        chat_runs: ChatRunService,
        runs: RunManager,
        session_store: SessionStateRepository,
        session_detail: ChatSessionDetailService,
        run_log: RunLog,
        base_llm_config: LLMConfig,
        sync_timeout_seconds: float = 120.0,
        sse_keepalive_seconds: float = 1.0,
        sse_max_replay_events: int = 500,
        provider_factory: ProviderFactory | None = None,
    ) -> None:
        self._auth = auth
        self._chat_runs = chat_runs
        self._runs = runs
        self._session_store = session_store
        self._session_detail = session_detail
        self._run_log = run_log
        self._base_llm_config = base_llm_config
        self._sync_timeout_seconds = max(0.5, float(sync_timeout_seconds))
        self._sse_keepalive_seconds = max(0.05, float(sse_keepalive_seconds))
        self._sse_max_replay_events = max(1, int(sse_max_replay_events))
        self._provider_factory = provider_factory or self._default_provider_factory
        self._run_meta: OrderedDict[str, _RunMeta] = OrderedDict()
        self._idempotency: OrderedDict[tuple[str, str, str], _IdempotencyEntry] = OrderedDict()
        # Synchronous reservation for concurrent submissions sharing the same request_id.
        self._inflight_idempotency: dict[
            tuple[str, str, str],
            tuple[str, asyncio.Future[tuple[str, str]]],
        ] = {}

    def _default_provider_factory(
        self,
        lease: ApiKeyLease,
        stream: bool,
        on_response: Callable[[ModelResponse], None],
    ) -> ProviderAdapter:
        """Construct an ephemeral DeepSeek flash ``ProviderAdapter`` bound to ``lease``.

        ``LLMConfig.api_key`` stays empty so the plaintext secret lives solely
        inside ``lease`` and stops working the instant ``lease.revoke()`` runs.
        ``context_window_tokens`` is always populated (from explicit config,
        shared preflight ``GET /models`` discovery, or safe fallback) so per-run
        adapters never issue redundant ``GET /models`` requests.
        """
        context_window = (
            self._base_llm_config.context_window_tokens
            or self._auth.discovered_context_window_tokens
            or DEFAULT_FALLBACK_CONTEXT_WINDOW_TOKENS
        )
        run_config = replace(
            self._base_llm_config,
            api_key="",
            base_url=DEEPSEEK_PUBLIC_BASE_URL,
            model=DEEPSEEK_PUBLIC_MODEL,
            context_window_tokens=context_window,
            profile_enabled=True,
            stream=stream,
        )
        return ProviderAdapter(
            run_config,
            api_key_provider=lease.get_secret_or_none,
            on_response=on_response,
        )

    async def submit(
        self,
        *,
        principal: str,
        lease: ApiKeyLease,
        request: PublicChatRequest,
    ) -> tuple[str, str, bool]:
        """Accept a public chat turn or replay an existing idempotent run.

        Returns ``(session_id, run_id, deduplicated)``. Always revokes ``lease``
        if dispatching is skipped (idempotency hit) or fails before execution.
        Concurrent submissions with the same ``request_id`` await the first
        in-flight dispatch instead of racing into duplicate model calls.
        """
        fingerprint = _request_fingerprint(request)
        idem_key: tuple[str, str, str] | None = None
        inflight_future: asyncio.Future[tuple[str, str]] | None = None

        if request.request_id is not None:
            idem_key = (principal, request.session_id or "", request.request_id)
            existing = self._idempotency.get(idem_key)
            if existing is not None:
                lease.revoke()
                if existing.fingerprint != fingerprint:
                    raise PublicRequestIdConflictError()
                return existing.session_id, existing.run_id, True

            inflight = self._inflight_idempotency.get(idem_key)
            if inflight is not None:
                inflight_fingerprint, existing_future = inflight
                lease.revoke()
                if inflight_fingerprint != fingerprint:
                    raise PublicRequestIdConflictError()
                session_id, run_id = await asyncio.shield(existing_future)
                return session_id, run_id, True

            inflight_future = asyncio.get_running_loop().create_future()
            # Retrieve exception when nobody else awaits the future so asyncio never warns.
            inflight_future.add_done_callback(
                lambda fut: fut.exception() if not fut.cancelled() else None
            )
            self._inflight_idempotency[idem_key] = (fingerprint, inflight_future)

        try:
            session_id, run_id = await self._dispatch_new_run(
                principal=principal,
                lease=lease,
                request=request,
            )
        except BaseException as exc:
            if idem_key is not None:
                self._inflight_idempotency.pop(idem_key, None)
            if inflight_future is not None and not inflight_future.done():
                if isinstance(exc, asyncio.CancelledError):
                    inflight_future.cancel()
                else:
                    inflight_future.set_exception(exc)
            raise

        if idem_key is not None and request.request_id is not None:
            entry = _IdempotencyEntry(
                fingerprint=fingerprint,
                session_id=session_id,
                run_id=run_id,
            )
            self._store_idempotency(idem_key, entry)
            if request.session_id is None:
                self._store_idempotency((principal, session_id, request.request_id), entry)
            self._inflight_idempotency.pop(idem_key, None)
            if inflight_future is not None and not inflight_future.done():
                inflight_future.set_result((session_id, run_id))

        return session_id, run_id, False

    async def _dispatch_new_run(
        self,
        *,
        principal: str,
        lease: ApiKeyLease,
        request: PublicChatRequest,
    ) -> tuple[str, str]:
        existing_state: AgentSessionState | None = None
        if request.session_id is not None:
            existing_state = await asyncio.to_thread(
                self._session_store.get_session,
                request.session_id,
                client_id=principal,
            )
            if existing_state is None:
                # Reject foreign sessions as 404 (never 403) before touching RunManager.
                unscoped = await asyncio.to_thread(
                    self._session_store.get_session_unscoped,
                    request.session_id,
                )
                if unscoped is not None:
                    lease.revoke()
                    raise PublicSessionNotFoundError()

        meta_holder: list[_RunMeta] = []
        baseline_usage = _extract_usage_totals(existing_state)

        def on_response(response: ModelResponse) -> None:
            if not meta_holder:
                return
            meta = meta_holder[0]
            usage_dto = meta.record_response(response)
            current_run_events().publish(
                PUBLIC_USAGE_INTERNAL_EVENT,
                usage_dto.model_dump(),
            )
            if extract_http_status_code(response.error) in {401, 403}:
                self._auth.invalidate_principal(principal)

        provider = self._provider_factory(lease, request.stream, on_response)
        internal_request = ChatRequest(
            session_id=request.session_id,
            client_id=principal,
            message=request.message,
            images=list(request.images),
            intent=request.intent,
            shop_id=request.shop_id,
            location=request.location,
            keyword=request.keyword,
            province_code=request.province_code,
            city_code=request.city_code,
            county_code=request.county_code,
            page_size=request.page_size,
            reasoning_effort=request.reasoning_effort,
        )

        # Allocate placeholder meta before dispatch so fast runs can record
        # responses immediately even before dispatch returns to this coroutine.
        pending_meta = _RunMeta(
            principal=principal,
            session_id=request.session_id or "",
            run_id="",
            baseline_usage=baseline_usage,
        )
        meta_holder.append(pending_meta)

        try:
            normalized, record = await self._chat_runs.dispatch(
                internal_request,
                provider_adapter=provider,
                on_cleanup=lease.revoke,
            )
        except SessionOwnershipError as exc:
            lease.revoke()
            raise PublicSessionNotFoundError() from exc
        except Exception:
            lease.revoke()
            raise

        session_id = normalized.session_id or record.session_id
        pending_meta.session_id = session_id
        pending_meta.run_id = record.run_id
        self._store_run_meta(record.run_id, pending_meta)
        return session_id, record.run_id

    async def execute_sync(
        self,
        *,
        principal: str,
        lease: ApiKeyLease,
        request: PublicChatRequest,
    ) -> tuple[int, PublicChatResponse]:
        """Submit a turn, wait up to ``sync_timeout_seconds``, and return ``(http_status, response)``."""
        session_id, run_id, _ = await self.submit(
            principal=principal,
            lease=lease,
            request=request,
        )
        record = await self._runs.wait(
            session_id,
            run_id,
            timeout=self._sync_timeout_seconds,
        )
        if record is None:
            current = self._runs.get_run(session_id, run_id)
            status: RunStatus = current.status if current is not None else "running"
            return (
                202,
                PublicChatResponse(
                    protocol_version=PUBLIC_PROTOCOL_VERSION,
                    session_id=session_id,
                    run_id=run_id,
                    status=status,
                    result=None,
                    usage=self._resolve_usage(run_id, state=None),
                    error=None,
                ),
            )

        response = await self._build_chat_response(
            principal=principal,
            session_id=session_id,
            run_id=run_id,
            run_status=record.status,
        )
        if (
            response.status == "failed"
            and response.error is not None
            and response.error.code == "invalid_api_key"
            and (response.result is None or response.result.reply_source != "model")
        ):
            return 401, response
        return 200, response

    async def get_session_snapshot(
        self,
        *,
        principal: str,
        session_id: str,
        run_id: str | None = None,
    ) -> PublicSessionResponse:
        """Return a sanitized public snapshot of an owned session."""
        state = await asyncio.to_thread(
            self._session_store.get_session,
            session_id,
            client_id=principal,
        )
        if state is None:
            raise PublicSessionNotFoundError()

        current_run = self._runs.current(session_id)
        if run_id is not None:
            target = self._runs.get_run(session_id, run_id)
            if target is None and not self._run_log.has_run(session_id, run_id):
                raise RunNotFoundError(session_id, run_id)
            active_run = target
        else:
            active_run = current_run

        session_status = _session_status_from(state, current_run)
        run_dto = (
            ChatRunDto(run_id=current_run.run_id, status=current_run.status)
            if current_run is not None
            else None
        )
        raw_detail = self._session_detail.project(
            state,
            status=session_status,
            current_run=run_dto,
        )

        resolved_run_id = active_run.run_id if active_run is not None else run_id
        resolved_status: RunStatus | None = None
        if active_run is not None:
            resolved_status = active_run.status
        elif state.status == "completed":
            resolved_status = "completed"
        elif state.status == "failed":
            resolved_status = "failed"
        elif state.status == "running":
            resolved_status = "running"

        meta = self._run_meta.get(resolved_run_id) if resolved_run_id else None
        result = None
        error = None
        if resolved_status is not None:
            resolved_status, result, error = project_public_result(
                state,
                raw_detail,
                run_status=resolved_status,
                model_error=meta.last_model_error if meta is not None else None,
                reply_source=meta.reply_source if meta is not None else None,
            )

        sanitized_detail = project_public_session_detail(state, raw_detail, error_detail=error)
        usage = self._resolve_usage(resolved_run_id, state=state) if resolved_run_id else None
        return PublicSessionResponse(
            protocol_version=PUBLIC_PROTOCOL_VERSION,
            session=sanitized_detail,
            run_id=resolved_run_id,
            status=resolved_status,
            result=result,
            usage=usage,
            error=error,
        )

    async def cancel_run(
        self,
        *,
        principal: str,
        session_id: str,
        run_id: str,
    ) -> PublicCancelResponse:
        """Cancel a specific run owned by ``principal`` with a fixed safe reason."""
        state = await asyncio.to_thread(
            self._session_store.get_session,
            session_id,
            client_id=principal,
        )
        if state is None:
            raise PublicSessionNotFoundError()

        record = await self._chat_runs.cancel(
            session_id,
            run_id=run_id,
            reason="client_cancelled",
        )
        refreshed = await asyncio.to_thread(
            self._session_store.get_session,
            session_id,
            client_id=principal,
        )
        session_status = _session_status_from(refreshed or state, record)
        return PublicCancelResponse(
            protocol_version=PUBLIC_PROTOCOL_VERSION,
            session_id=session_id,
            run_id=record.run_id,
            status=record.status,
            session_status=session_status,
        )

    def has_owned_run_stream(self, session_id: str, run_id: str) -> bool:
        return self._run_log.has_run(session_id, run_id)

    async def verify_session_owner(self, *, principal: str, session_id: str) -> None:
        state = await asyncio.to_thread(
            self._session_store.get_session,
            session_id,
            client_id=principal,
        )
        if state is None:
            raise PublicSessionNotFoundError()

    async def subscribe_public_events(
        self,
        *,
        principal: str,
        session_id: str,
        run_id: str,
        after_id: int | None = None,
    ) -> AsyncIterator[tuple[int, PublicStreamEvent] | Heartbeat]:
        """Stream projected public events for ``run_id`` and finish with a terminal ``result``."""
        source = self._run_log.subscribe(
            session_id,
            run_id,
            after_id=after_id,
            heartbeat_seconds=self._sse_keepalive_seconds,
            max_replay_events=self._sse_max_replay_events,
        )
        last_seen_id = after_id or 0
        reset_emitted = False
        observed_reply_source: str | None = None
        observed_model_error: dict[str, Any] | None = None

        async for item in source:
            if isinstance(item, Heartbeat):
                yield item
                continue
            last_seen_id = max(last_seen_id, item.id)
            if item.kind == "event" and item.event == "assistant.completed":
                if isinstance(item.data.get("reply_source"), str):
                    observed_reply_source = item.data["reply_source"]
                if isinstance(item.data.get("model_error"), dict) and item.data["model_error"]:
                    observed_model_error = dict(item.data["model_error"])
            projected = project_stream_event(item)
            if projected is None:
                continue
            yield (item.id, projected)
            if projected.event == "reset":
                reset_emitted = True
                return

        if reset_emitted:
            return

        # RunLog.subscribe exits once the book is sealed and drained.
        record = self._runs.get_run(session_id, run_id)
        run_status: RunStatus = record.status if record is not None else "completed"
        if run_status not in TERMINAL:
            return

        head = self._run_log.head_id(session_id, run_id)
        result_id = (head if head is not None else last_seen_id) + 1
        if after_id is not None and after_id >= result_id:
            return

        response = await self._build_chat_response(
            principal=principal,
            session_id=session_id,
            run_id=run_id,
            run_status=run_status,
            observed_reply_source=observed_reply_source,
            observed_model_error=observed_model_error,
            include_map_context=True,
        )
        result_event = PublicStreamEvent(
            protocol_version=PUBLIC_PROTOCOL_VERSION,
            event="result",
            session_id=session_id,
            run_id=run_id,
            at=utc_now_iso(),
            data={
                "status": response.status,
                "result": response.result.model_dump(mode="json") if response.result is not None else None,
                "usage": response.usage.model_dump(mode="json") if response.usage is not None else None,
                "error": response.error.model_dump(mode="json") if response.error is not None else None,
            },
        )
        yield (result_id, result_event)

    async def _build_chat_response(
        self,
        *,
        principal: str,
        session_id: str,
        run_id: str,
        run_status: RunStatus,
        observed_reply_source: str | None = None,
        observed_model_error: dict[str, Any] | None = None,
        include_map_context: bool = False,
    ) -> PublicChatResponse:
        state = await asyncio.to_thread(
            self._session_store.get_session,
            session_id,
            client_id=principal,
        )
        if state is None:
            raise PublicSessionNotFoundError()
        record = self._runs.get_run(session_id, run_id)
        session_status = _session_status_from(state, record)
        run_dto = ChatRunDto(run_id=run_id, status=run_status)
        detail = self._session_detail.project(state, status=session_status, current_run=run_dto)
        meta = self._run_meta.get(run_id)
        model_error = observed_model_error or (meta.last_model_error if meta is not None else None)
        reply_source = observed_reply_source or (meta.reply_source if meta is not None else None)
        final_status, result, error = project_public_result(
            state,
            detail,
            run_status=run_status,
            model_error=model_error,
            reply_source=reply_source,
            include_map_context=include_map_context,
        )
        usage = self._resolve_usage(run_id, state=state)
        return PublicChatResponse(
            protocol_version=PUBLIC_PROTOCOL_VERSION,
            session_id=session_id,
            run_id=run_id,
            status=final_status,
            result=result,
            usage=usage,
            error=error,
        )

    def _resolve_usage(
        self,
        run_id: str,
        *,
        state: AgentSessionState | None,
    ) -> PublicUsageDto:
        meta = self._run_meta.get(run_id)
        if meta is not None and meta.calls > 0:
            return meta.to_usage_dto()
        # Fallback delta from state.working_memory["usage_totals"] for custom/stub adapters.
        if state is not None:
            after = _extract_usage_totals(state)
            before = meta.baseline_usage if meta is not None else {}
            delta_calls = max(0, after.get("calls", 0) - before.get("calls", 0))
            if delta_calls > 0:
                prompt = max(0, after.get("prompt_tokens", 0) - before.get("prompt_tokens", 0))
                completion = max(0, after.get("completion_tokens", 0) - before.get("completion_tokens", 0))
                cache_hit = max(0, after.get("cache_hit_tokens", 0) - before.get("cache_hit_tokens", 0))
                return project_usage_dict(
                    {
                        "prompt_tokens": prompt,
                        "completion_tokens": completion,
                        "total_tokens": prompt + completion,
                        "cache_hit_tokens": cache_hit,
                        "calls": delta_calls,
                    }
                )
        return PublicUsageDto()

    def _store_run_meta(self, run_id: str, meta: _RunMeta) -> None:
        self._run_meta[run_id] = meta
        self._run_meta.move_to_end(run_id)
        while len(self._run_meta) > _MAX_RUN_META_ENTRIES:
            self._run_meta.popitem(last=False)

    def _store_idempotency(
        self,
        key: tuple[str, str, str],
        entry: _IdempotencyEntry,
    ) -> None:
        self._idempotency[key] = entry
        self._idempotency.move_to_end(key)
        while len(self._idempotency) > _MAX_IDEMPOTENCY_ENTRIES:
            self._idempotency.popitem(last=False)
