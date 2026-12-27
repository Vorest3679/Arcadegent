"""Generic agent execution kernel: main/worker loops, events and session state.

The kernel knows turns, tools, model calls and workers, but not the application
request/response DTOs. ``TurnInput`` carries the opaque application request
through context building and domain hooks; ``TurnResult`` carries the final
state and the domain-projected response back to the application facade.
"""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.agent._logging import get_logger, log_exception_frames, log_ref
from app.agent.artifacts.sink import ArtifactSink
from app.agent.context.assembler import ContextAssembler
from app.agent.context.compaction import ContextCompactor, DEFAULT_COMPACTION_THRESHOLD
from app.agent.context.renderer import (
    CONTEXT_UPDATES_KEY,
    ContextRenderer,
    ContextTrigger,
    is_compaction_turn,
)
from app.agent.context.turn_recorder import append_turn, save_session
from app.agent.llm.model_gateway import ThinkRequest
from app.agent.llm.provider_adapter import (
    ERROR_IMAGE_INVALID,
    ERROR_IMAGE_NOT_SUPPORTED,
    ProviderAdapter,
)
from app.agent.runtime.actions import ToolActions
from app.agent.runtime.agent_loop import STATUS_COMPLETED, AgentLoop, LoopOutcome, LoopSpec
from app.agent.runtime.domain_port import BaseTurnDomain, TurnDomain
from app.agent.runtime.events import (
    KernelEvent,
    RunPublisher,
    bind_run_events,
    current_run_events,
    emit_agent_changed,
    publish as publish_event,
    publish_assistant_text,
    reset_run_events,
)
from app.agent.runtime.lifecycle import (
    AgentEnvironment,
    LifecycleContext,
    LifecycleDispatcher,
    LifecyclePhase,
    LifecycleScope,
    RunScope,
    StateView,
    TurnScope,
)
from app.agent.runtime.budget import DEFAULT_WORKER_MAX_STEPS, RunBudget
from app.agent.runtime.ports import SessionStore
from app.agent.runtime.worker_runner import ActiveWorkerSlots, WorkerDispatch, WorkerRunner
from app.agent.skills.execution import SkillExecution
from app.agent.skills.registry import SkillRegistry
from app.agent.runtime.session_state import (
    IMAGE_REPLAY_MEMORY_KEY,
    AgentSessionState,
    AgentTurn,
    SessionOwnershipError,
    ensure_working_memory_shape,
    reasoning_effort_from_memory,
    reset_turn_scratch,
    set_reasoning_effort,
)
from app.agent.subagents.roster import AgentDefinition
from app.agent.subagents.subagent_builder import SubAgentBuilder
from app.agent.tools.registry import ToolRegistry

logger = get_logger(__name__)

# Optional per-run provider override bound for the duration of one turn so
# concurrent runs can supply isolated adapters without mutating the shared kernel.
_run_provider: ContextVar[ProviderAdapter | None] = ContextVar("agent_run_provider", default=None)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _short(text: str | None, *, limit: int = 120) -> str:
    if not isinstance(text, str):
        return ""
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return f"{compact[: max(1, limit - 3)].rstrip()}..."


def _new_output_id() -> str:
    return f"out_{uuid4().hex[:12]}"


@dataclass(frozen=True)
class TurnInput:
    """One kernel turn: generic fields plus the opaque application request."""

    session_id: str | None
    client_id: str | None
    message: str
    request: Any
    request_payload: dict[str, Any]
    # Validated image attachments carried on this user turn (kept out of request_payload).
    images: tuple[dict[str, Any], ...] = ()
    # Session-level thinking effort; ``None`` keeps agent-level YAML defaults.
    reasoning_effort: str | None = None


@dataclass(frozen=True)
class TurnResult:
    """Kernel outcome handed back to the application facade."""

    session_id: str
    text: str
    status: str
    reply_source: str
    model_error: dict[str, Any] | None
    output_id: str | None
    state: AgentSessionState
    response: Any


class AgentKernel:
    """Main-agent/worker execution kernel with an injected turn domain."""

    def __init__(
        self,
        *,
        context_builder: ContextAssembler,
        subagent_builder: SubAgentBuilder,
        tool_registry: ToolRegistry,
        provider_adapter: ProviderAdapter,
        session_store: SessionStore,
        worker_max_steps: int = DEFAULT_WORKER_MAX_STEPS,
        step_timeout_seconds: float | None = 180.0,
        max_consecutive_same_tool_calls: int | None = 5,
        context_window_tokens: int | None = None,
        compaction_threshold: float = DEFAULT_COMPACTION_THRESHOLD,
        skill_registry: SkillRegistry | None = None,
        domain: TurnDomain | None = None,
        artifacts: ArtifactSink | None = None,
        context_renderer: ContextRenderer | None = None,
        compactor: ContextCompactor | None = None,
    ) -> None:
        self._context_builder = context_builder
        self._subagent_builder = subagent_builder
        self._tool_registry = tool_registry
        self._provider_adapter = provider_adapter
        self._session_store = session_store
        self._worker_max_steps = max(1, worker_max_steps)
        self._step_timeout_seconds = (
            step_timeout_seconds if (step_timeout_seconds is not None and step_timeout_seconds > 0) else None
        )
        self._max_consecutive_same_tool_calls = (
            max_consecutive_same_tool_calls
            if (max_consecutive_same_tool_calls is not None and max_consecutive_same_tool_calls > 0)
            else None
        )
        self._context_window_tokens = (
            context_window_tokens if (context_window_tokens is not None and context_window_tokens > 0) else None
        )
        self._compaction_threshold = compaction_threshold
        self._skill_registry = skill_registry
        self._domain: TurnDomain = domain or BaseTurnDomain()
        self._lifecycle = LifecycleDispatcher(self._domain)
        self._artifacts = artifacts or ArtifactSink()
        self._context_renderer = context_renderer or ContextRenderer(
            snapshot_fn=self._context_snapshot,
        )
        self._compactor = compactor
        self._entry_name = subagent_builder.entry_name
        # Shared by every worker dispatch so overlapping workers agree on the
        # parent's live ``active_subagent``.
        self._worker_slots = ActiveWorkerSlots(entry_name=self._entry_name)

    def _context_snapshot(
        self,
        *,
        state: AgentSessionState,
        request: Any,
        subagent: AgentDefinition,
        trigger: ContextTrigger,
    ) -> dict[str, Any]:
        """Domain snapshot plus kernel-level runtime state (thinking effort)."""
        snapshot = dict(
            self._domain.context_snapshot(
                state=state,
                request=request,
                subagent=subagent,
                trigger=trigger,
            )
        )
        effort = reasoning_effort_from_memory(state.working_memory)
        if effort is not None:
            snapshot["reasoning_effort"] = effort
        return snapshot

    async def refresh_model_metadata(self) -> None:
        """Best-effort warmup of provider model limits (such as ``context_window``)."""
        refresher = getattr(self._provider_adapter, "refresh_model_metadata", None)
        if callable(refresher):
            await refresher()

    def _active_provider(self) -> ProviderAdapter:
        override = _run_provider.get()
        return override if override is not None else self._provider_adapter

    def _resolve_compactor(self) -> ContextCompactor:
        override = _run_provider.get()
        if override is not None:
            return ContextCompactor(
                provider_adapter=override,
                context_renderer=self._context_renderer,
                session_store=self._session_store,
                context_window_tokens=self._context_window_tokens,
                threshold_ratio=self._compaction_threshold,
                call_timeout_seconds=self._step_timeout_seconds,
            )
        if self._compactor is not None:
            return self._compactor
        return ContextCompactor(
            provider_adapter=self._provider_adapter,
            context_renderer=self._context_renderer,
            session_store=self._session_store,
            context_window_tokens=self._context_window_tokens,
            threshold_ratio=self._compaction_threshold,
            call_timeout_seconds=self._step_timeout_seconds,
        )

    def _new_loop(self, turn: TurnInput) -> AgentLoop:
        # Built per run from the current attributes, so replaced collaborators
        # (tests, evaluation wiring) take effect.
        async def spawn_worker(
            *,
            state: AgentSessionState,
            worker_name: str,
            task: str,
            spawnable: tuple[str, ...],
            budget: RunBudget | None,
        ) -> WorkerDispatch:
            # One runner per dispatch; a loop that never spawns (including the
            # worker loops) does not allocate one. The hook runs the worker
            # concurrently and commits it later in model order.
            runner = WorkerRunner(
                request=turn.request,
                request_payload=turn.request_payload,
                domain=self._domain,
                artifacts=self._artifacts,
                session_store=self._session_store,
                subagent_builder=self._subagent_builder,
                skill_registry=self._skill_registry,
                new_context=self._lifecycle_context,
                emit=self._emit,
                safe_emit=self._safe_emit,
                run_loop=lambda spec: self._new_loop(turn).run(spec),
                slots=self._worker_slots,
                context_renderer=self._context_renderer,
            )
            return await runner.start(
                state=state,
                worker_name=worker_name,
                task=task,
                spawnable=spawnable,
                budget=(budget or self._new_budget()).child(),
            )

        actions = ToolActions(
            tool_registry=self._tool_registry,
            domain=self._domain,
            artifacts=self._artifacts,
            session_store=self._session_store,
            subagent_builder=self._subagent_builder,
            emit=self._emit,
            spawn_worker=spawn_worker,
            context_renderer=self._context_renderer,
            request=turn.request,
        )
        return AgentLoop(
            context_builder=self._context_builder,
            tool_registry=self._tool_registry,
            provider_adapter=self._active_provider(),
            domain=self._domain,
            actions=actions,
            new_context=self._lifecycle_context,
            emit=self._emit,
            finish_step=self._finish_step,
            compactor=self._resolve_compactor(),
            step_timeout_seconds=self._step_timeout_seconds,
            max_consecutive_same_tool_calls=self._max_consecutive_same_tool_calls,
        )

    def _new_budget(self) -> RunBudget:
        return RunBudget(worker_max_steps=self._worker_max_steps)

    def _environment(self) -> AgentEnvironment:
        return AgentEnvironment(
            provider=self._active_provider(),
            tools=self._tool_registry,
            skill_registry=self._skill_registry,
        )

    def _lifecycle_context(
        self,
        scope: LifecycleScope,
        phase: LifecyclePhase,
        *,
        session_id: str,
        **kwargs: Any,
    ) -> LifecycleContext:
        return LifecycleContext(
            scope=scope,
            phase=phase,
            env=self._environment(),
            session_id=session_id,
            events=current_run_events(),
            logger=logger,
            **kwargs,
        )

    async def _emit(self, ctx: LifecycleContext) -> None:
        await self._lifecycle.emit(ctx)

    async def _safe_emit(self, ctx: LifecycleContext) -> None:
        await self._lifecycle.emit_safe(ctx)

    async def _finish_step(self, ctx: LifecycleContext) -> None:
        ctx.phase = LifecyclePhase.UNMOUNTED
        await self._safe_emit(ctx)

    async def run_turn(
        self,
        turn: TurnInput,
        *,
        events: RunPublisher,
        provider_adapter: ProviderAdapter | None = None,
    ) -> TurnResult:
        """Execute one turn, binding the run publisher and optional per-run provider."""
        token = bind_run_events(events)
        provider_token = _run_provider.set(provider_adapter)
        try:
            return await self._run_turn(turn)
        finally:
            _run_provider.reset(provider_token)
            reset_run_events(token)

    async def _run_turn(self, turn: TurnInput) -> TurnResult:
        session_id = turn.session_id or f"s_{uuid4().hex[:12]}"
        state = await asyncio.to_thread(self._session_store.get_or_create_session, session_id)
        self._bind_client_scope(state, turn.client_id)
        state.status = "running"
        state.last_error = None
        state.updated_at = _utc_now_iso()
        state.working_memory = ensure_working_memory_shape(state.working_memory)
        if turn.reasoning_effort is not None:
            set_reasoning_effort(state.working_memory, turn.reasoning_effort)
        # Not saved yet: the user turn below is the first write of this run.
        run_ctx = self._lifecycle_context(
            LifecycleScope.RUN,
            LifecyclePhase.CREATE,
            session_id=session_id,
            run=RunScope(session_id=session_id, state=StateView(state)),
        )
        try:
            await self._emit(run_ctx)
            run_ctx.phase = LifecyclePhase.MOUNT
            await self._emit(run_ctx)
            result = await self._run_turn_session(turn=turn, session_id=session_id, state=state)
            run_ctx.reason = "completed"
            return result
        except asyncio.CancelledError as exc:
            # The session layer's terminal hook records the cancelled state
            # after the task has stopped; keep the saved context untouched.
            run_ctx.error = exc
            run_ctx.reason = "cancelled"
            run_ctx.phase = LifecyclePhase.ERROR
            await self._safe_emit(run_ctx)
            raise
        except Exception as exc:
            run_ctx.error = exc
            run_ctx.reason = "failed"
            run_ctx.phase = LifecyclePhase.ERROR
            await self._safe_emit(run_ctx)
            error_message = _short(f"{type(exc).__name__}: {exc}", limit=280) if str(exc) else type(exc).__name__
            state.status = "failed"
            state.last_error = error_message
            state.working_memory["last_error"] = {"message": error_message}
            state.updated_at = _utc_now_iso()
            await save_session(self._session_store, state)
            publish_event(
                KernelEvent.SESSION_FAILED,
                {
                    "error": error_message,
                    "active_subagent": state.active_subagent,
                },
            )
            logger.error(
                "chat.failed session_ref=%s exception_type=%s app_frames=%s",
                log_ref(session_id),
                type(exc).__name__,
                log_exception_frames(exc),
            )
            raise
        finally:
            run_ctx.phase = LifecyclePhase.UNMOUNTED
            await self._safe_emit(run_ctx)
            state.skill_execution = SkillExecution()
            # Safety net: a leaked worker slot must not pin this session state
            # for the rest of the process or leak into a later turn.
            self._worker_slots.clear(state)

    async def _run_turn_session(
        self,
        *,
        turn: TurnInput,
        session_id: str,
        state: AgentSessionState,
    ) -> TurnResult:
        state.turn_index += 1
        state.skill_execution = SkillExecution()
        state.active_subagent = self._entry_name
        state.working_memory = reset_turn_scratch(state.working_memory)
        # Generic artifact lifecycle is a kernel invariant: a domain may add its
        # legacy keys in a turn-mount hook, but never has to remember this step.
        self._artifacts.begin_turn(state.working_memory)
        turn_scope = TurnScope(
            session_id=session_id,
            turn_index=state.turn_index,
            state=StateView(state),
            request=turn.request,
        )
        ctx = self._lifecycle_context(
            LifecycleScope.TURN,
            LifecyclePhase.CREATE,
            session_id=session_id,
            turn=turn_scope,
            turn_index=state.turn_index,
        )
        try:
            await self._emit(ctx)
            ctx.phase = LifecyclePhase.MOUNT
            await self._emit(ctx)
            return await self._run_turn_session_body(
                turn=turn,
                session_id=session_id,
                state=state,
                ctx=ctx,
            )
        except asyncio.CancelledError as exc:
            ctx.error = exc
            ctx.reason = "cancelled"
            await self._emit_turn_error(ctx)
            raise
        except Exception as exc:
            ctx.error = exc
            ctx.reason = "failed"
            await self._emit_turn_error(ctx)
            raise
        finally:
            ctx.phase = LifecyclePhase.UNMOUNTED
            await self._safe_emit(ctx)

    async def _emit_turn_error(self, ctx: LifecycleContext) -> None:
        ctx.phase = LifecyclePhase.ERROR
        await self._safe_emit(ctx)
        if not ctx.before_unmount_done:
            ctx.before_unmount_done = True
            ctx.phase = LifecyclePhase.BEFORE_UNMOUNT
            await self._safe_emit(ctx)

    async def _run_turn_session_body(
        self,
        *,
        turn: TurnInput,
        session_id: str,
        state: AgentSessionState,
        ctx: LifecycleContext,
    ) -> TurnResult:
        request_payload = turn.request_payload
        logger.info(
            "chat.start session_ref=%s turn_index=%s domain=%s message_chars=%s image_count=%s",
            log_ref(session_id),
            state.turn_index,
            self._domain.turn_summary(state),
            len(turn.message),
            len(turn.images),
        )

        # Persist the user turn and session.started before the first cancellable
        # discovery operation, so cancellation during refresh cannot lose input.
        user_payload = dict(request_payload)
        user_payload.pop("images", None)
        if turn.images:
            stored_images: list[dict[str, Any]] = []
            replay_entries: list[dict[str, Any]] = []
            for image in turn.images:
                item = dict(image)
                raw_id = item.get("id")
                image_id = raw_id if isinstance(raw_id, str) and raw_id.strip() else f"img_{uuid4().hex[:12]}"
                item["id"] = image_id
                stored_images.append(item)
                raw_url = str(item.get("url") or "")
                replay_entries.append(
                    {
                        "id": image_id,
                        "name": item.get("name"),
                        "mime_type": item.get("mime_type"),
                        "size_bytes": item.get("size_bytes"),
                        "width": item.get("width"),
                        "height": item.get("height"),
                        "external_url": raw_url if not raw_url.lower().startswith("data:") else None,
                    }
                )
            user_payload["images"] = stored_images
            user_turn_index = sum(
                1
                for existing in state.turns
                if existing.role == "user"
                and existing.scope == "conversation"
                and not is_compaction_turn(existing)
            )
            replay_index = state.working_memory.get(IMAGE_REPLAY_MEMORY_KEY)
            if not isinstance(replay_index, dict):
                replay_index = {}
                state.working_memory[IMAGE_REPLAY_MEMORY_KEY] = replay_index
            replay_index[str(user_turn_index)] = replay_entries
        user_updates = self._context_renderer.capture_updates(
            state=state,
            request=turn.request,
            subagent=self._subagent_builder.get(self._entry_name),
            scope="conversation",
            trigger="user_turn",
        )
        if user_updates:
            user_payload[CONTEXT_UPDATES_KEY] = user_updates
        user_turn = AgentTurn(
            role="user",
            content=turn.message,
            agent=self._entry_name,
            scope="conversation",
            payload=user_payload,
        )
        append_turn(state, user_turn)
        await save_session(self._session_store, state)
        publish_event(
            KernelEvent.SESSION_STARTED,
            {
                **self._domain.session_event_fields(state),
                "model": "react-runtime",
                "active_subagent": state.active_subagent,
            },
        )
        emit_agent_changed(
            to_agent=state.active_subagent,
            reason="session.started",
        )

        if self._skill_registry is not None:
            await asyncio.to_thread(self._skill_registry.refresh)
        outcome = await self._run_main_agent(
            turn=turn,
            session_id=session_id,
            state=state,
            ctx=ctx,
            budget=self._new_budget(),
        )
        final_text = outcome.text
        output_id = outcome.output_id
        model_error = None if outcome.status == STATUS_COMPLETED else outcome.error
        self._exclude_rejected_images_from_context(
            state=state,
            user_turn=user_turn,
            model_error=model_error,
        )

        reply_source = "model"
        if not final_text:
            logger.warning(
                "chat.fallback session_ref=%s reason=empty_model_output has_last_error=%s",
                log_ref(session_id),
                bool(state.working_memory.get("last_error")),
            )
            final_text = self._domain.fallback_reply(state, turn.request)
            reply_source = "fallback"
            output_id = None

        if output_id is None:
            # The reply was not published as model output (summary tool, fallback):
            # show it as a new output so earlier outputs stay sealed.
            output_id = _new_output_id()
            publish_assistant_text(final_text, output_id=output_id, stream_mode="synthetic", agent_name=self._entry_name)
        append_turn(
            state,
            AgentTurn(
                role="assistant",
                content=final_text,
                agent=self._entry_name,
                scope="conversation",
                payload={
                    "final": True,
                    "reply_source": reply_source,
                    "map_artifacts": self._domain.turn_display_snapshot(state),
                },
            ),
        )
        if model_error is None:
            await self._compact_after_turn(turn=turn, state=state)
        response = await self._domain.build_response(
            session_id=session_id,
            state=state,
            final_text=final_text,
        )
        if ctx.turn is not None:
            ctx.turn.final_text = final_text
        ctx.response = response
        ctx.before_unmount_done = True
        ctx.phase = LifecyclePhase.BEFORE_UNMOUNT
        await self._emit(ctx)
        state.active_subagent = self._entry_name
        state.working_memory["reply"] = final_text
        state.updated_at = _utc_now_iso()
        if model_error is not None:
            state.status = "failed"
            state.last_error = _short(
                str(model_error.get("message") or "model call failed"),
                limit=280,
            )
        else:
            state.status = "completed"
            state.last_error = None
        await save_session(self._session_store, state)
        publish_event(
            KernelEvent.SESSION_FAILED if model_error else KernelEvent.ASSISTANT_COMPLETED,
            {
                "reply": final_text,
                "active_subagent": state.active_subagent,
                "reply_source": reply_source,
                "model_error": model_error,
                "error": state.last_error,
            },
            output_id=output_id,
        )
        logger.info(
            "chat.done session_ref=%s domain=%s reply_chars=%s",
            log_ref(session_id),
            self._domain.turn_summary(state),
            len(final_text),
        )
        return TurnResult(
            session_id=session_id,
            text=final_text,
            status=state.status,
            reply_source=reply_source,
            model_error=model_error,
            output_id=output_id,
            state=state,
            response=response,
        )

    async def _compact_after_turn(
        self,
        *,
        turn: TurnInput,
        state: AgentSessionState,
    ) -> None:
        """Compact memory while the KV cache is still warm if the final reply crossed 85%."""
        compactor = self._resolve_compactor()
        node = self._subagent_builder.node(self._entry_name)
        if await compactor.resolve_context_window_tokens(model=node.model) is None:
            return
        profile = node.profile
        context = self._context_builder.build(
            session_state=state,
            request=turn.request,
            subagent=profile,
        )
        think_request = ThinkRequest(
            instructions=context.instructions,
            messages=context.messages,
            tools=await self._tool_registry.tool_definitions(allowed_tools=profile.allowed_tools),
            model=node.model,
            reasoning_effort=reasoning_effort_from_memory(state.working_memory) or node.reasoning_effort,
            hints={
                **self._domain.runtime_hints(state),
                "active_subagent": profile.name,
                "request": turn.request_payload,
                "memory": state.working_memory,
            },
            session_id=state.session_id,
        )
        trigger = await compactor.check_threshold(state=state, request=think_request)
        if trigger is not None:
            await compactor.compact(state=state, request=think_request, trigger=trigger)

    async def _run_main_agent(
        self,
        *,
        turn: TurnInput,
        session_id: str,
        state: AgentSessionState,
        ctx: LifecycleContext,
        budget: RunBudget,
    ) -> LoopOutcome:
        node = self._subagent_builder.node(self._entry_name)
        spec = LoopSpec(
            session_id=session_id,
            state=state,
            node=node,
            request=turn.request,
            request_payload=turn.request_payload,
            budget=budget,
            scope={"turn": ctx.turn},
        )

        return await self._new_loop(turn).run(spec)

    @staticmethod
    def _exclude_rejected_images_from_context(
        *,
        state: AgentSessionState,
        user_turn: AgentTurn,
        model_error: dict[str, Any] | None,
    ) -> None:
        """Keep rejected images in UI history while omitting them from future model prompts.

        Without this mark, a follow-up text-only turn in the same session would
        replay the rejected image block and fail again.
        """
        if not isinstance(model_error, dict):
            return
        err_type = str(model_error.get("type") or "")
        if err_type == ERROR_IMAGE_NOT_SUPPORTED:
            for existing in state.turns:
                if existing.role != "user" or existing.scope != "conversation":
                    continue
                if isinstance(existing.payload, dict) and existing.payload.get("images"):
                    existing.payload["images_excluded_from_context"] = True
                    existing.payload["images_context_reason"] = ERROR_IMAGE_NOT_SUPPORTED
        elif err_type == ERROR_IMAGE_INVALID:
            if isinstance(user_turn.payload, dict) and user_turn.payload.get("images"):
                user_turn.payload["images_excluded_from_context"] = True
                user_turn.payload["images_context_reason"] = ERROR_IMAGE_INVALID

    def _bind_client_scope(self, state: AgentSessionState, client_id: str | None) -> None:
        """Attach a browser-owned client id to new sessions and reject cross-client writes."""
        if client_id is None:
            return
        if state.client_id is not None and state.client_id != client_id:
            raise SessionOwnershipError(state.session_id)
        if state.client_id is None:
            state.client_id = client_id
