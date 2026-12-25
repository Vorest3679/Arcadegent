"""Public projection service shared by Public Chat API v1 (and future ACP).

All external responses, session snapshots, and SSE envelopes pass through this
whitelist projection so internal state (``client_id``, ``working_memory``,
model transcripts/reasoning, tool arguments/results, worker internals,
compaction prompts/summaries, raw upstream errors, and API keys) can never
leave the server.
"""

from __future__ import annotations

from typing import Any

from app.agent.runtime.events import domain_event
from app.agent.runtime.session_state import AgentSessionState
from app.protocol.messages import ArcadeShopSummaryDto, ChatSessionDetailDto
from app.protocol.public_api import (
    PUBLIC_PROTOCOL_VERSION,
    PublicArcadeShopDto,
    PublicChatResult,
    PublicErrorDetail,
    PublicReplySourceType,
    PublicStreamChatResult,
    PublicStreamEvent,
    PublicUsageDto,
)
from app.services.chat.chat_session_export import sanitize_session_detail_for_public
from app.session.events import ControlEvent, RunEvent
from app.session.models import TERMINAL, RunStatus
from app.session.run_log import StreamEvent

PUBLIC_USAGE_INTERNAL_EVENT = domain_event("public_api", "usage")

PUBLIC_ERROR_MESSAGES: dict[str, str] = {
    "invalid_api_key": "提供的 DeepSeek API Key 无效或已失效。",
    "llm_insufficient_balance": "DeepSeek 账户余额不足，请充值后重试。",
    "llm_rate_limited": "上游模型服务请求过于频繁，请稍后重试。",
    "provider_not_configured": "模型服务未就绪，请检查 API Key 后重试。",
    "image_not_supported": "当前配置的模型不支持图片输入，请改用文字提问或更换支持视觉的模型。",
    "image_invalid": "图片链接无法访问或图片格式不被上游模型接受，请检查链接或更换图片后重试。",
    "model_error": "上游模型服务调用失败，请稍后重试。",
    "step_limit": "本轮任务步骤已达到上限，请简化问题后重试。",
    "tool_error": "工具调用失败，请稍后重试。",
    "run_cancelled": "本次运行已取消。",
    "agent_failed": "任务执行失败，请稍后重试。",
    "public_api_disabled": "对外 Chat API 当前已关闭。",
    "upstream_unavailable": "上游模型鉴权服务暂不可用，请稍后重试。",
    "session_not_found": "未找到对应会话。",
    "run_not_found": "未找到对应运行记录。",
    "session_busy": "当前会话仍在处理中，请稍后再试。",
    "run_conflict": "指定运行已不是当前最新运行。",
    "request_id_conflict": "相同的 request_id 与原请求参数不一致。",
    "invalid_request": "请求参数不合法。",
    "rate_limited": "请求过于频繁，请稍后重试。",
    "stream_limit_exceeded": "当前并发流式连接已达上限，请稍后重试。",
    "service_draining": "服务正在关闭，暂不接受新请求。",
    "public_api_error": "服务内部处理失败，请稍后重试。",
}


def public_error(
    code: str,
    *,
    retry_after_seconds: int | None = None,
) -> PublicErrorDetail:
    """Build a sanitized error detail strictly from the whitelisted code table."""
    safe_code = code if code in PUBLIC_ERROR_MESSAGES else "agent_failed"
    return PublicErrorDetail(
        code=safe_code,
        message=PUBLIC_ERROR_MESSAGES[safe_code],
        retry_after_seconds=retry_after_seconds,
    )


def extract_http_status_code(model_error: dict[str, Any] | None) -> int | None:
    """Return structured HTTP status code from a provider error dict, if present."""
    if not isinstance(model_error, dict):
        return None
    raw = model_error.get("status_code")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return None


def classify_model_error(
    model_error: dict[str, Any] | None,
    *,
    fallback_code: str = "agent_failed",
) -> PublicErrorDetail:
    """Map an internal model/runtime error dict into a stable public error code."""
    if not isinstance(model_error, dict):
        return public_error(fallback_code)
    err_type = str(model_error.get("type") or "").strip().lower()
    status_code = extract_http_status_code(model_error)

    if status_code in {401, 403} or err_type == "invalid_api_key":
        return public_error("invalid_api_key")
    if status_code == 402 or err_type == "llm_insufficient_balance":
        return public_error("llm_insufficient_balance")
    if status_code == 429 or err_type == "llm_rate_limited":
        return public_error("llm_rate_limited")
    if err_type == "provider_not_configured":
        return public_error("provider_not_configured")
    if err_type == "image_not_supported":
        return public_error("image_not_supported")
    if err_type == "image_invalid":
        return public_error("image_invalid")
    if err_type in {"step_limit", "max_steps"}:
        return public_error("step_limit")
    if err_type == "tool_error":
        return public_error("tool_error")
    if err_type in {
        "http_error",
        "timeout_error",
        "url_error",
        "provider_error",
        "stream_incomplete",
        "unexpected_error",
    }:
        return public_error("model_error")
    return public_error(fallback_code)


def project_public_session_detail(
    state: AgentSessionState,
    detail: ChatSessionDetailDto,
    *,
    error_detail: PublicErrorDetail | None = None,
) -> ChatSessionDetailDto:
    """Sanitize a session detail DTO for public callers.

    Removes hidden compaction anchors/steps and replaces raw ``last_error``
    strings with a whitelisted public message so internal exception text never
    leaves the server.
    """
    sanitized = sanitize_session_detail_for_public(state, detail)
    safe_last_error: str | None = None
    if error_detail is not None:
        safe_last_error = error_detail.message
    elif sanitized.last_error:
        safe_last_error = PUBLIC_ERROR_MESSAGES["agent_failed"]
    if safe_last_error != sanitized.last_error:
        sanitized = sanitized.model_copy(update={"last_error": safe_last_error})
    return sanitized


def _extract_state_model_error(state: AgentSessionState) -> dict[str, Any] | None:
    memory = state.working_memory if isinstance(state.working_memory, dict) else {}
    raw_model_error = memory.get("model_error")
    if isinstance(raw_model_error, dict) and raw_model_error:
        return raw_model_error
    raw_last_error = memory.get("last_error")
    if isinstance(raw_last_error, dict) and raw_last_error:
        return raw_last_error
    return None


def _format_hour_number(value: int | float | str | None) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            num = float(stripped)
        except ValueError:
            return stripped
    elif isinstance(value, (int, float)):
        num = float(value)
    else:
        return None
    if num < 0 or num > 48:
        return None
    next_day = num >= 24
    total_minutes = round((num % 24) * 60)
    hours, minutes = divmod(total_minutes, 60)
    clock = f"{hours:02d}:{minutes:02d}"
    return f"次日{clock}" if next_day else clock


def format_open_hours(
    start_time: int | float | str | None,
    end_time: int | float | str | None,
) -> str | None:
    """Format legacy start/end hour numbers into a compact opening-hours label."""
    start = _format_hour_number(start_time)
    end = _format_hour_number(end_time)
    if start and end:
        return f"{start}-{end}"
    if start:
        return f"{start}起"
    if end:
        return f"至{end}"
    return None


def project_public_shop(shop: ArcadeShopSummaryDto) -> PublicArcadeShopDto:
    """Project an internal ``ArcadeShopSummaryDto`` into the compact public shop DTO."""
    return PublicArcadeShopDto(
        id=shop.id,
        name=shop.name,
        address=shop.address,
        county_name=shop.county_name,
        titles=list(shop.titles),
        price=shop.price,
        open_hours=format_open_hours(shop.start_time, shop.end_time),
        distance_m=shop.distance_m,
        geo=shop.geo,
    )


def project_public_result(
    state: AgentSessionState,
    detail: ChatSessionDetailDto,
    *,
    run_status: RunStatus,
    model_error: dict[str, Any] | None = None,
    reply_source: str | None = None,
    include_map_context: bool = False,
) -> tuple[RunStatus, PublicChatResult | None, PublicErrorDetail | None]:
    """Project the final public status, structured result, and error of a run.

    Sync responses receive the compact ``PublicChatResult``; SSE ``result``
    events set ``include_map_context=True`` to include ``client_location`` and
    ``destination``.
    """
    if run_status not in TERMINAL:
        return run_status, None, None

    effective_model_error = model_error or _extract_state_model_error(state)
    reply_text = (detail.reply or "").strip()
    compact_shops = [project_public_shop(shop) for shop in detail.shops]

    def _build_result(source: PublicReplySourceType) -> PublicChatResult:
        if include_map_context:
            return PublicStreamChatResult(
                reply=reply_text,
                intent=detail.intent,
                shops=compact_shops,
                route=detail.route,
                reply_source=source,
                client_location=detail.client_location,
                destination=(
                    project_public_shop(detail.destination)
                    if detail.destination is not None
                    else None
                ),
            )
        return PublicChatResult(
            reply=reply_text,
            intent=detail.intent,
            shops=compact_shops,
            route=detail.route,
            reply_source=source,
        )

    if run_status == "cancelled":
        partial_result = _build_result("partial") if reply_text else None
        return "cancelled", partial_result, public_error("run_cancelled")

    degraded = (
        run_status == "failed"
        or state.status == "failed"
        or effective_model_error is not None
        or reply_source == "fallback"
    )
    if degraded:
        err = classify_model_error(
            effective_model_error,
            fallback_code="model_error" if reply_source == "fallback" else "agent_failed",
        )
        fallback_result = _build_result("fallback") if reply_text else None
        return "failed", fallback_result, err

    safe_source: PublicReplySourceType = "fallback" if reply_source == "fallback" else "model"
    return "completed", _build_result(safe_source), None


def project_usage_dict(raw: dict[str, Any] | None) -> PublicUsageDto:
    """Normalize internal usage counters into the public ``PublicUsageDto``."""
    data = raw if isinstance(raw, dict) else {}
    prompt = _safe_nonneg_int(data.get("prompt_tokens", data.get("input_tokens")))
    completion = _safe_nonneg_int(data.get("completion_tokens", data.get("output_tokens")))
    total = _safe_nonneg_int(data.get("total_tokens"))
    if total == 0 and (prompt > 0 or completion > 0):
        total = prompt + completion
    cache_hit = _safe_nonneg_int(data.get("cache_hit_tokens", data.get("cached_input_tokens")))
    calls = _safe_nonneg_int(data.get("calls"))
    return PublicUsageDto(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        cache_hit_tokens=cache_hit,
        calls=calls,
    )


def _safe_nonneg_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)) and value >= 0:
        return int(value)
    return 0


def project_stream_event(envelope: StreamEvent) -> PublicStreamEvent | None:
    """Project one internal ``RunLog`` ``StreamEvent`` into a public SSE envelope.

    Returns ``None`` for internal-only events (workers, subagent handoffs,
    compaction internals, raw artifact pushes, internal session failures) so
    only whitelisted public semantics cross the wire.
    """
    if envelope.kind == "control":
        if envelope.event == ControlEvent.RUN_STATE:
            status = envelope.status or str(envelope.data.get("status") or "")
            if not status:
                return None
            return PublicStreamEvent(
                protocol_version=PUBLIC_PROTOCOL_VERSION,
                event="run.state",
                session_id=envelope.session_id,
                run_id=envelope.run_id,
                at=envelope.at,
                data={"status": status},
            )
        if envelope.event == ControlEvent.STREAM_RESET:
            return PublicStreamEvent(
                protocol_version=PUBLIC_PROTOCOL_VERSION,
                event="reset",
                session_id=envelope.session_id,
                run_id=envelope.run_id,
                at=envelope.at,
                data={
                    "reason": "cursor_evicted",
                    "head_id": envelope.data.get("head_id"),
                },
            )
        return None

    if envelope.kind != "event":
        return None

    data = envelope.data if isinstance(envelope.data, dict) else {}

    if envelope.event == RunEvent.ASSISTANT_TOKEN:
        delta = data.get("delta")
        if not isinstance(delta, str) or not delta:
            return None
        payload: dict[str, Any] = {
            "output_id": envelope.output_id,
            "delta": delta,
        }
        active_subagent = data.get("active_subagent")
        if isinstance(active_subagent, str) and active_subagent:
            payload["active_subagent"] = active_subagent
        stream_mode = data.get("stream_mode")
        if isinstance(stream_mode, str) and stream_mode:
            payload["stream_mode"] = stream_mode
        return PublicStreamEvent(
            protocol_version=PUBLIC_PROTOCOL_VERSION,
            event="message.delta",
            session_id=envelope.session_id,
            run_id=envelope.run_id,
            at=envelope.at,
            data=payload,
        )

    if envelope.event == RunEvent.ASSISTANT_COMPLETED:
        reply = data.get("reply")
        text = reply if isinstance(reply, str) else ""
        reply_source = data.get("reply_source")
        safe_source = "fallback" if reply_source == "fallback" else "model"
        payload = {
            "output_id": envelope.output_id,
            "text": text,
            "reply_source": safe_source,
        }
        active_subagent = data.get("active_subagent")
        if isinstance(active_subagent, str) and active_subagent:
            payload["active_subagent"] = active_subagent
        return PublicStreamEvent(
            protocol_version=PUBLIC_PROTOCOL_VERSION,
            event="message.completed",
            session_id=envelope.session_id,
            run_id=envelope.run_id,
            at=envelope.at,
            data=payload,
        )

    if envelope.event in {RunEvent.TOOL_STARTED, RunEvent.TOOL_COMPLETED, RunEvent.TOOL_FAILED}:
        name = data.get("tool")
        if not isinstance(name, str) or not name:
            return None
        tool_status = (
            "started"
            if envelope.event == RunEvent.TOOL_STARTED
            else "completed"
            if envelope.event == RunEvent.TOOL_COMPLETED
            else "failed"
        )
        payload = {
            "call_id": data.get("call_id"),
            "name": name,
            "agent": data.get("active_subagent"),
            "status": tool_status,
        }
        return PublicStreamEvent(
            protocol_version=PUBLIC_PROTOCOL_VERSION,
            event="tool",
            session_id=envelope.session_id,
            run_id=envelope.run_id,
            at=envelope.at,
            data=payload,
        )

    if envelope.event == PUBLIC_USAGE_INTERNAL_EVENT:
        usage = project_usage_dict(data)
        return PublicStreamEvent(
            protocol_version=PUBLIC_PROTOCOL_VERSION,
            event="usage",
            session_id=envelope.session_id,
            run_id=envelope.run_id,
            at=envelope.at,
            data=usage.model_dump(),
        )

    return None
