"""One ReAct loop shared by the main agent and workers.

The loop builds context, calls the model, runs the proposed tools and decides
how it ends. The main agent and a worker differ only in ``LoopSpec``: which
state they mutate, whether model text is published to the run, and whether an
unresolved tool error fails the loop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import uuid4

from app.agent._logging import get_logger, log_ref
from app.agent.context.assembler import ContextAssembler
from app.agent.context.compaction import ContextCompactor
from app.agent.context.turn_recorder import record_model_call
from app.agent.llm.model_gateway import ThinkRequest, ThinkResult, think
from app.agent.llm.provider_adapter import ModelResponse, ProviderAdapter
from app.agent.runtime.domain_port import TurnDomain
from app.agent.runtime.actions import RepeatedToolCallError, ToolActions
from app.agent.runtime.events import publish_assistant_text
from app.agent.runtime.lifecycle import (
    LifecycleContext,
    LifecyclePhase,
    LifecycleScope,
    StateView,
    StepPolicy,
    StepScope,
)
from app.agent.runtime.budget import ConsecutiveToolCallGuard, RunBudget
from app.agent.runtime.session_state import AgentSessionState, reasoning_effort_from_memory
from app.agent.subagents.agent_node import AgentNode
from app.agent.subagents.roster import AgentDefinition
from app.agent.tools.execution import CAP_CONCLUDES_TURN
from app.agent.tools.registry import ToolExecutionResult, ToolRegistry

logger = get_logger(__name__)

STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_STEP_LIMIT = "step_limit"
STATUS_REPEATED_TOOL_CALL = "repeated_tool_call"
STATUS_STEP_TIMEOUT = "step_timeout"

# Safety cap for consecutive empty-text, zero-tool-call responses when step
# counts are unbounded.
_MAX_UNBOUNDED_BLANK_STEPS = 5


@dataclass
class LoopOutcome:
    """How one agent loop (main or worker) ended.

    ``text`` is the final text when the loop produced one, even if the status is
    ``failed`` (a worker that recovered in prose after an unresolved tool error).
    ``error`` carries ``type``/``message``: the model error, an unresolved tool
    error, or the step-limit notice. ``pending_tool_error`` is the unresolved
    tool error still standing when the step budget ran out. ``tool_errors`` is
    every tool failure seen in the loop, in order, including ones a later
    success recovered from.
    """

    status: str
    text: str | None = None
    output_id: str | None = None
    error: dict[str, Any] | None = None
    pending_tool_error: str | None = None
    tool_errors: list[str] = field(default_factory=list)

ContextFactory = Callable[..., LifecycleContext]
LifecycleCall = Callable[[LifecycleContext], Awaitable[None]]


def _new_output_id() -> str:
    return f"out_{uuid4().hex[:12]}"


@dataclass
class LoopSpec:
    """Everything that distinguishes one loop run from another."""

    session_id: str
    state: AgentSessionState
    node: AgentNode
    request: Any
    request_payload: dict[str, Any]
    budget: RunBudget
    # Lifecycle scope fields for step contexts (``turn=`` or ``worker=``/``worker_run_id=``).
    scope: dict[str, Any] = field(default_factory=dict)
    worker_run_id: str | None = None
    # Main agent: stream/publish model text and mark the final reply evidence.
    publish_text: bool = True
    # Persist tool evidence into the session store as it happens (main agent only;
    # a worker's evidence is committed to the parent when it finishes).
    persist: bool = True
    # Worker: a tool error still unresolved at the end fails the loop.
    fail_on_tool_error: bool = False

    @property
    def profile(self) -> AgentDefinition:
        return self.node.profile

    @property
    def kind(self) -> str:
        return "worker" if self.worker_run_id else "chat"

    @property
    def label(self) -> str:
        return "worker" if self.worker_run_id else "agent"


class AgentLoop:
    """Runs the step loop for a ``LoopSpec`` and returns a ``LoopOutcome``."""

    def __init__(
        self,
        *,
        context_builder: ContextAssembler,
        tool_registry: ToolRegistry,
        provider_adapter: ProviderAdapter,
        domain: TurnDomain,
        actions: ToolActions,
        new_context: ContextFactory,
        emit: LifecycleCall,
        finish_step: LifecycleCall,
        compactor: ContextCompactor | None = None,
        step_timeout_seconds: float | None = 180.0,
        max_consecutive_same_tool_calls: int | None = 5,
    ) -> None:
        self._context_builder = context_builder
        self._tool_registry = tool_registry
        self._provider_adapter = provider_adapter
        self._domain = domain
        self._actions = actions
        self._new_context = new_context
        self._emit = emit
        self._finish_step = finish_step
        self._compactor = compactor
        self._step_timeout_seconds = (
            step_timeout_seconds if (step_timeout_seconds is not None and step_timeout_seconds > 0) else None
        )
        self._max_consecutive_same_tool_calls = (
            max_consecutive_same_tool_calls
            if (max_consecutive_same_tool_calls is not None and max_consecutive_same_tool_calls > 0)
            else None
        )

    async def run(self, spec: LoopSpec) -> LoopOutcome:
        state = spec.state
        profile = spec.profile
        outcome = LoopOutcome(status=STATUS_STEP_LIMIT)
        final_text: str | None = None
        output_id: str | None = None
        model_error: dict[str, Any] | None = None
        loop_guard_error: dict[str, Any] | None = None
        step_timeout_error: dict[str, Any] | None = None
        pending_tool_error: str | None = None
        tool_call_guard = ConsecutiveToolCallGuard(self._max_consecutive_same_tool_calls)
        consecutive_blank_steps = 0

        while not spec.budget.exhausted:
            step = spec.budget.next()
            step_ctx = self._new_context(
                LifecycleScope.STEP,
                LifecyclePhase.CREATE,
                session_id=spec.session_id,
                turn_index=state.turn_index,
                step=StepScope(index=step, policy=StepPolicy(), state=StateView(state)),
                **spec.scope,
            )
            response: ModelResponse | None = None
            turns_after_model = len(state.turns)
            try:
                await self._emit(step_ctx)
                state.active_subagent = profile.name
                context = self._context_builder.build(
                    session_state=state,
                    request=spec.request,
                    subagent=profile,
                )
                tools = await self._tool_registry.tool_definitions(allowed_tools=profile.allowed_tools)
                hints: dict[str, Any] = {
                    **self._domain.runtime_hints(state),
                    **(step_ctx.step.policy.runtime_hints if step_ctx.step is not None else {}),
                    "active_subagent": profile.name,
                }
                if spec.worker_run_id:
                    hints["worker_run_id"] = spec.worker_run_id
                hints["request"] = spec.request_payload
                hints["memory"] = state.working_memory
                # Chat turns carry a session-level choice that overrides the
                # agent YAML default; kernels without one keep the node value.
                effort = reasoning_effort_from_memory(state.working_memory) or spec.node.reasoning_effort
                think_request = ThinkRequest(
                    instructions=context.instructions,
                    messages=context.messages,
                    tools=tools,
                    model=spec.node.model,
                    reasoning_effort=effort,
                    hints=hints,
                    session_id=spec.session_id,
                )
                if self._compactor is not None:
                    scope = "worker" if spec.worker_run_id else "conversation"
                    trigger = await self._compactor.check_threshold(
                        state=state,
                        request=think_request,
                        scope=scope,
                    )
                    if trigger is not None:
                        compacted = await self._compactor.compact(
                            state=state,
                            request=think_request,
                            trigger=trigger,
                            scope=scope,
                            worker_run_id=spec.worker_run_id,
                            persist=spec.persist,
                            publish_events=spec.publish_text,
                        )
                        if compacted:
                            context = self._context_builder.build(
                                session_state=state,
                                request=spec.request,
                                subagent=profile,
                            )
                            think_request = replace(
                                think_request,
                                instructions=context.instructions,
                                messages=context.messages,
                            )

                self._log_context(spec, step, len(think_request.messages))
                step_output_id = _new_output_id()

                timeout_cm = (
                    asyncio.timeout(self._step_timeout_seconds)
                    if self._step_timeout_seconds is not None
                    else nullcontext()
                )
                try:
                    async with timeout_cm:
                        thought = await self._call_model(
                            spec,
                            output_id=step_output_id,
                            request=think_request,
                        )
                        response, published = thought.response, thought.published
                        text = (response.text or "").strip()
                        # A text response without tool calls becomes the final reply, which
                        # the main agent persists as its own assistant turn. Mark the
                        # evidence so the context projection does not replay it twice.
                        final_reply = (
                            spec.publish_text and response.error is None and not response.tool_calls and bool(text)
                        )
                        record_model_call(
                            state=state,
                            response=response,
                            agent_name=profile.name,
                            step=step,
                            worker_run_id=spec.worker_run_id,
                            final_reply=final_reply,
                        )
                        turns_after_model = len(state.turns)
                        if response.response_id:
                            state.previous_response_id = response.response_id
                        self._log_step(spec, step, response)

                        if response.error is not None:
                            model_error = dict(response.error)
                            state.working_memory["last_error"] = {
                                "message": model_error.get("message"),
                                "type": model_error.get("type"),
                                "source": "model",
                            }
                            logger.warning(
                                "%s.model_error session_ref=%s step=%s error_ref=%s",
                                spec.kind,
                                log_ref(spec.session_id),
                                step,
                                log_ref(str(model_error.get("type") or "unknown")),
                            )
                            break

                        if response.tool_calls:
                            consecutive_blank_steps = 0
                            results = await self._actions.execute_tool_calls(
                                session_id=spec.session_id,
                                session_state=state,
                                tool_calls=response.tool_calls,
                                profile=profile,
                                worker_run_id=spec.worker_run_id,
                                persist=spec.persist,
                                step_ctx=step_ctx,
                                budget=spec.budget,
                                tool_call_guard=tool_call_guard,
                            )
                            outcome.tool_errors.extend(
                                result.error_message or "tool execution failed"
                                for result in results
                                if result.status != "completed"
                            )
                            if spec.fail_on_tool_error:
                                # Sync this batch before a concluding tool can end the loop:
                                # a same-batch failure must still fail, while a clean batch
                                # recovers an error left by an earlier batch.
                                pending_tool_error = self._batch_tool_error(results)
                            reply = self._concluding_reply(results)
                            if reply is not None:
                                final_text = reply
                                break
                            continue

                        if text:
                            final_text = text
                            output_id = step_output_id if published else None
                            break

                        # Blank text without tool calls is not an answer: try another step,
                        # bounded by a safety cap when step counts are unlimited.
                        consecutive_blank_steps += 1
                        if not spec.budget.bounded and consecutive_blank_steps >= _MAX_UNBOUNDED_BLANK_STEPS:
                            model_error = {
                                "type": "empty_response_loop",
                                "message": "模型连续返回空响应，已中断本次执行。",
                            }
                            state.working_memory["last_error"] = {
                                "message": model_error["message"],
                                "type": model_error["type"],
                                "source": "model",
                            }
                            break
                except RepeatedToolCallError as exc:
                    loop_guard_error = {
                        "type": "repeated_tool_call",
                        "message": exc.message,
                    }
                    state.working_memory["last_error"] = {
                        "message": exc.message,
                        "type": "repeated_tool_call",
                        "source": "guard",
                    }
                    break
                except TimeoutError:
                    timeout_label = (
                        f"{self._step_timeout_seconds:g}" if self._step_timeout_seconds is not None else "180"
                    )
                    timeout_message = f"单步调用超过 {timeout_label} 秒上限，已强制打断。"
                    if response is not None and response.tool_calls:
                        await self._record_timed_out_tool_calls(
                            spec=spec,
                            tool_calls=response.tool_calls,
                            turns_after_model=turns_after_model,
                            step_ctx=step_ctx,
                            message=timeout_message,
                        )
                    step_timeout_error = {
                        "type": "step_timeout",
                        "message": timeout_message,
                    }
                    state.working_memory["last_error"] = {
                        "message": timeout_message,
                        "type": "step_timeout",
                        "source": "timeout",
                    }
                    logger.warning(
                        "%s.step_timeout session_ref=%s step=%s timeout_s=%s",
                        spec.kind,
                        log_ref(spec.session_id),
                        step,
                        self._step_timeout_seconds,
                    )
                    break
            finally:
                await self._finish_step(step_ctx)

        outcome.text = final_text
        outcome.output_id = output_id
        if loop_guard_error is not None:
            outcome.status = STATUS_REPEATED_TOOL_CALL
            outcome.error = loop_guard_error
        elif step_timeout_error is not None:
            outcome.status = STATUS_STEP_TIMEOUT
            outcome.error = step_timeout_error
        elif model_error is not None:
            outcome.status = STATUS_FAILED
            outcome.error = model_error
        elif final_text is None:
            outcome.status = STATUS_STEP_LIMIT
            outcome.error = {
                "type": "step_limit",
                "message": f"{spec.label} exhausted its step budget",
            }
            outcome.pending_tool_error = pending_tool_error
        elif pending_tool_error is not None:
            outcome.status = STATUS_FAILED
            outcome.error = {"type": "tool_error", "message": pending_tool_error}
        else:
            outcome.status = STATUS_COMPLETED
        return outcome

    async def _record_timed_out_tool_calls(
        self,
        *,
        spec: LoopSpec,
        tool_calls: list[Any],
        turns_after_model: int,
        step_ctx: LifecycleContext,
        message: str,
    ) -> None:
        """Close any unrecorded tool_calls after a step timeout so transcript pairing stays valid."""
        recorded_ids = {
            turn.call_id
            for turn in spec.state.turns[turns_after_model:]
            if turn.role == "tool" and turn.call_id
        }
        for call in tool_calls:
            if call.call_id in recorded_ids:
                continue
            synthetic = ToolExecutionResult(
                call_id=call.call_id,
                tool_name=call.name,
                status="failed",
                output={"error": {"type": "step_timeout", "message": message}},
                error_message=message,
            )
            await self._actions.record_tool_result(
                state=spec.state,
                result=synthetic,
                agent_name=spec.profile.name,
                profile=spec.profile,
                worker_run_id=spec.worker_run_id,
                tool_arguments=call.arguments if isinstance(call.arguments, dict) else {},
                persist=spec.persist,
                step_ctx=step_ctx,
                clear_error=False,
            )

    @staticmethod
    def _batch_tool_error(results: list[ToolExecutionResult]) -> str | None:
        """Last failed result in a batch; a later success never erases an earlier failure."""
        error: str | None = None
        for result in results:
            if result.status != "completed":
                error = result.error_message or "tool execution failed"
        return error

    @staticmethod
    def _concluding_reply(results: list[ToolExecutionResult]) -> str | None:
        """Reply of the last completed ``concludes_turn`` tool in the batch, if non-blank."""
        reply: str | None = None
        for result in results:
            if result.status != "completed" or CAP_CONCLUDES_TURN not in result.capabilities:
                continue
            candidate = result.output.get("reply")
            if isinstance(candidate, str) and candidate.strip():
                reply = candidate.strip()
        return reply

    async def _call_model(self, spec: LoopSpec, *, output_id: str, request: ThinkRequest) -> ThinkResult:
        """Run one model call; the main agent publishes its text as one output."""
        on_text = None
        if spec.publish_text:

            def on_text(text: str, stream_mode: str) -> None:
                publish_assistant_text(
                    text, output_id=output_id, stream_mode=stream_mode, agent_name=spec.profile.name
                )

        return await think(self._provider_adapter, request, on_text=on_text)

    def _log_context(self, spec: LoopSpec, step: int, message_count: int) -> None:
        if spec.worker_run_id:
            logger.debug(
                "worker.context session_ref=%s worker_ref=%s run_ref=%s step=%s allowed_tool_count=%s message_count=%s",
                log_ref(spec.session_id),
                log_ref(spec.profile.name),
                log_ref(spec.worker_run_id),
                step,
                len(spec.profile.allowed_tools),
                message_count,
            )
            return
        logger.debug(
            "chat.context session_ref=%s step=%s subagent_ref=%s allowed_tool_count=%s message_count=%s",
            log_ref(spec.session_id),
            step,
            log_ref(spec.state.active_subagent),
            len(spec.profile.allowed_tools),
            message_count,
        )

    def _log_step(self, spec: LoopSpec, step: int, response: ModelResponse) -> None:
        if spec.worker_run_id:
            logger.info(
                "worker.step session_ref=%s worker_ref=%s run_ref=%s step=%s tool_calls=%s has_text=%s",
                log_ref(spec.session_id),
                log_ref(spec.profile.name),
                log_ref(spec.worker_run_id),
                step,
                len(response.tool_calls),
                bool(response.text),
            )
            return
        logger.info(
            "chat.step session_ref=%s step=%s subagent_ref=%s tool_calls=%s has_text=%s",
            log_ref(spec.session_id),
            step,
            log_ref(spec.state.active_subagent),
            len(response.tool_calls),
            bool(response.text),
        )
