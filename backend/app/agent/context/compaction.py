"""Silent context reset (memory compaction) driven by completion token usage."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from dataclasses import dataclass, replace
from typing import Any
from uuid import uuid4

from app.agent._logging import get_logger, log_ref
from app.agent.context.renderer import (
    COMPACTION_CONTINUE_PROMPT,
    ContextRenderer,
    is_compaction_turn,
    latest_compaction_index,
)
from app.agent.context.turn_recorder import append_turn, record_usage_only, save_session
from app.agent.llm.model_gateway import ThinkRequest, think
from app.agent.llm.provider_adapter import ModelResponse, ProviderAdapter
from app.agent.runtime.events import KernelEvent, publish as publish_event
from app.agent.runtime.ports import SessionStore
from app.agent.runtime.session_state import AgentSessionState, TurnScope

logger = get_logger(__name__)

DEFAULT_COMPACTION_THRESHOLD = 0.85

COMPACTION_PROMPT = (
    "【系统记忆压缩指令】\n"
    "当前会话上下文已接近长度上限，请立即对以上对话历史执行记忆压缩。\n"
    "要求：\n"
    "1. 禁止调用任何工具，直接输出纯文本的结构化摘要，作为后续会话的新历史记忆基准。\n"
    "2. 必须忠实保留以下关键信息（不要编造、不要遗漏）：\n"
    "   - 【当前任务状态】：用户最新意图、当前进行到的步骤、尚未完成的待办事项；\n"
    "   - 【用户需求与约束】：明确的偏好、地点/范围、筛选条件、排除项与关键上下文；\n"
    "   - 【已核实的关键事实】：工具返回或已确认的核心实体名称、ID、数值、坐标/地址与结论；\n"
    "   - 【已完成交互结论】：之前已给出的重要回答或决策要点。\n"
    "3. 去除冗余寒暄、重复尝试和无用中间过程，语言精炼、条目清晰，便于模型无缝续接上下文。"
)

ERROR_COMPACTION_TIMEOUT = "compaction_timeout"
ERROR_COMPACTION_MODEL_ERROR = "compaction_model_error"
ERROR_COMPACTION_EMPTY_SUMMARY = "compaction_empty_summary"
ERROR_COMPACTION_FAILED = "compaction_failed"


@dataclass(frozen=True)
class CompactionTrigger:
    """Deterministic threshold reading that triggers a compaction reset."""

    tokens_before: int
    context_limit: int


def _positive_int(value: Any) -> int:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return int(value)
    return 0


def latest_reported_tokens(state: AgentSessionState, scope: TurnScope) -> int:
    """Return token usage reported by the latest completion after the latest compaction anchor."""
    scoped = [turn for turn in state.turns if turn.scope == scope]
    anchor_idx = latest_compaction_index(scoped)
    active_turns = scoped[anchor_idx + 1 :] if anchor_idx is not None else scoped
    for turn in reversed(active_turns):
        if turn.role != "assistant" or not isinstance(turn.payload, dict):
            continue
        model = turn.payload.get("model")
        if not isinstance(model, dict) or model.get("error"):
            continue
        usage = model.get("usage")
        if not isinstance(usage, dict):
            continue
        inp = _positive_int(usage.get("input_tokens"))
        if inp > 0:
            return inp + _positive_int(usage.get("output_tokens"))
        total = _positive_int(usage.get("total_tokens"))
        if total > 0:
            return total
    return 0


def _has_pending_tool_calls(messages: list[dict[str, Any]]) -> bool:
    pending: set[str] = set()
    for item in messages:
        if item.get("role") == "tool":
            if isinstance(item.get("tool_call_id"), str):
                pending.discard(item["tool_call_id"])
            continue
        chat = item.get("chat_message")
        if isinstance(chat, dict):
            for call in chat.get("tool_calls") or ():
                if isinstance(call, dict) and isinstance(call.get("id"), str):
                    pending.add(call["id"])
        for out in item.get("responses_output") or ():
            if isinstance(out, dict) and out.get("type") == "function_call":
                cid = out.get("call_id") or out.get("id")
                if isinstance(cid, str):
                    pending.add(cid)
    return bool(pending)


class ContextCompactor:
    """Checks completion token usage against context limit and executes Layer-2 compaction."""

    def __init__(
        self,
        *,
        provider_adapter: ProviderAdapter,
        context_renderer: ContextRenderer,
        session_store: SessionStore,
        context_window_tokens: int | None = None,
        threshold_ratio: float = DEFAULT_COMPACTION_THRESHOLD,
        call_timeout_seconds: float | None = 180.0,
    ) -> None:
        self._provider_adapter = provider_adapter
        self._context_renderer = context_renderer
        self._session_store = session_store
        self._context_window_tokens = _positive_int(context_window_tokens) or None
        self._threshold_ratio = threshold_ratio
        self._call_timeout_seconds = (
            call_timeout_seconds if (call_timeout_seconds is not None and call_timeout_seconds > 0) else None
        )

    async def resolve_context_window_tokens(self, *, model: str | None = None) -> int | None:
        """Resolve context limit: explicit override first, then provider metadata."""
        if self._context_window_tokens is not None:
            return self._context_window_tokens
        resolver = getattr(self._provider_adapter, "resolve_context_window_tokens", None)
        if callable(resolver):
            return _positive_int(await resolver(model=model)) or None
        return _positive_int(getattr(self._provider_adapter, "context_window_tokens", None)) or None

    async def check_threshold(
        self,
        *,
        state: AgentSessionState,
        request: ThinkRequest,
        scope: TurnScope = "conversation",
    ) -> CompactionTrigger | None:
        """Return a trigger when latest completion usage reaches the threshold, else None."""
        if not self._can_compact(state=state, scope=scope, messages=request.messages):
            return None
        tokens = latest_reported_tokens(state, scope)
        if tokens <= 0:
            return None
        limit = await self.resolve_context_window_tokens(model=request.model)
        if limit is None:
            return None
        threshold = max(1, int(limit * self._threshold_ratio))
        if tokens < threshold:
            return None
        return CompactionTrigger(tokens_before=tokens, context_limit=limit)

    async def compact(
        self,
        *,
        state: AgentSessionState,
        request: ThinkRequest,
        trigger: CompactionTrigger,
        scope: TurnScope = "conversation",
        worker_run_id: str | None = None,
        persist: bool = True,
        publish_events: bool = True,
    ) -> bool:
        """Execute a silent compaction reset and persist the new Layer-2 anchor."""
        tokens = trigger.tokens_before
        limit = trigger.context_limit
        compaction_id = f"cmp_{uuid4().hex[:10]}"
        event_base = {
            "compaction_id": compaction_id,
            "active_subagent": state.active_subagent,
            "worker_run_id": worker_run_id,
        }
        if publish_events:
            publish_event(
                KernelEvent.CONTEXT_COMPACTION_STARTED,
                {**event_base, "tokens_before": tokens, "context_limit": limit},
            )
        logger.info(
            "context.compaction.started session_ref=%s agent_ref=%s scope=%s tokens_before=%s context_limit=%s",
            log_ref(state.session_id),
            log_ref(state.active_subagent),
            scope,
            tokens,
            limit,
        )

        summary = ""
        error_code: str | None = None
        error_type = ""
        try:
            response = await self._call_compaction(
                request,
                session_id=request.session_id or state.session_id,
            )
            record_usage_only(state=state, response=response)
            summary = (response.text or "").strip()
            if response.error is not None:
                error_code = ERROR_COMPACTION_MODEL_ERROR
                error_type = str(response.error.get("type") or "model_error")
            elif not summary:
                error_code = ERROR_COMPACTION_EMPTY_SUMMARY
                error_type = "empty_summary"
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            error_code = ERROR_COMPACTION_TIMEOUT
            error_type = "TimeoutError"
        except Exception as exc:
            error_code = ERROR_COMPACTION_FAILED
            error_type = type(exc).__name__

        succeeded = error_code is None
        turn = self._context_renderer.capture_compaction(
            state=state,
            scope=scope,
            summary=summary if succeeded else "",
            compaction_id=compaction_id,
            tokens_before=tokens,
            context_limit=limit,
            threshold_ratio=self._threshold_ratio,
            worker_run_id=worker_run_id,
            status="completed" if succeeded else "failed",
            error=error_code,
        )
        append_turn(state, turn)
        if persist:
            await save_session(self._session_store, state)
        if publish_events:
            if succeeded:
                publish_event(
                    KernelEvent.CONTEXT_COMPACTION_COMPLETED,
                    {**event_base, "tokens_before": tokens, "context_limit": limit},
                )
            else:
                publish_event(
                    KernelEvent.CONTEXT_COMPACTION_FAILED,
                    {**event_base, "error": error_code},
                )
        if succeeded:
            logger.info(
                "context.compaction.completed session_ref=%s agent_ref=%s scope=%s tokens_before=%s summary_chars=%s",
                log_ref(state.session_id),
                log_ref(state.active_subagent),
                scope,
                tokens,
                len(summary),
            )
        else:
            logger.warning(
                "context.compaction.failed session_ref=%s agent_ref=%s scope=%s error_code=%s error_type=%s",
                log_ref(state.session_id),
                log_ref(state.active_subagent),
                scope,
                error_code,
                error_type,
            )
        return succeeded

    async def _call_compaction(
        self,
        request: ThinkRequest,
        *,
        session_id: str | None = None,
    ) -> ModelResponse:
        compaction_req = replace(
            request,
            messages=[*request.messages, {"role": "user", "content": COMPACTION_PROMPT}],
            hints={**(request.hints or {}), "compaction": True},
            session_id=session_id if session_id is not None else request.session_id,
        )
        timeout_cm = (
            asyncio.timeout(self._call_timeout_seconds)
            if self._call_timeout_seconds is not None
            else nullcontext()
        )
        async with timeout_cm:
            first = await think(self._provider_adapter, compaction_req, on_text=None)
            response = first.response
            if self._needs_toolless_retry(response, compaction_req.tools):
                retry_req = replace(compaction_req, tools=[])
                retried = await think(self._provider_adapter, retry_req, on_text=None)
                response = retried.response
            return response

    @staticmethod
    def _needs_toolless_retry(response: ModelResponse, tools: list[dict[str, Any]]) -> bool:
        if not tools or response.error is not None:
            return False
        has_text = bool((response.text or "").strip())
        return not has_text and bool(response.tool_calls)

    @staticmethod
    def _can_compact(*, state: AgentSessionState, scope: TurnScope, messages: list[dict[str, Any]]) -> bool:
        if len(messages) < 2:
            return False
        scoped = [turn for turn in state.turns if turn.scope == scope]
        if scoped and is_compaction_turn(scoped[-1]):
            return False
        return not _has_pending_tool_calls(messages)


__all__ = [
    "COMPACTION_CONTINUE_PROMPT",
    "COMPACTION_PROMPT",
    "DEFAULT_COMPACTION_THRESHOLD",
    "ERROR_COMPACTION_EMPTY_SUMMARY",
    "ERROR_COMPACTION_FAILED",
    "ERROR_COMPACTION_MODEL_ERROR",
    "ERROR_COMPACTION_TIMEOUT",
    "CompactionTrigger",
    "ContextCompactor",
    "latest_reported_tokens",
]
