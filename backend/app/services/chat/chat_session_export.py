"""Project one owned session into a portable JSON/Markdown export.

The export is built exclusively from the already-projected
``ChatSessionDetailDto`` plus the session title from ``visible_turns``, so
internal working memory, model evidence and client credentials never reach the
exported document.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.agent.context.renderer import is_compaction_turn
from app.agent.runtime.session_state import AgentSessionState
from app.protocol.messages import (
    ChatCompactionStepDto,
    ChatHistoryTurnDto,
    ChatImageAttachmentDto,
    ChatSessionDetailDto,
    ChatSessionExportDto,
    ChatSessionUsageDto,
    ChatTextStepDto,
    ChatToolStepDto,
    ChatTurnStepDto,
)
from app.services.chat.chat_session_summary import build_title, visible_turns

ROLE_HEADINGS: dict[str, str] = {
    "user": "User",
    "assistant": "Assistant",
    "tool": "Tool",
}


def export_timestamp() -> str:
    """UTC ISO8601 timestamp recorded on the exported snapshot."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sanitize_session_detail_for_public(
    state: AgentSessionState,
    detail: ChatSessionDetailDto,
) -> ChatSessionDetailDto:
    """Drop hidden compaction anchors and internal compaction step markers from a session detail."""
    turns = _exportable_turns(state, detail)
    if turns != detail.turns or len(turns) != detail.turn_count:
        return detail.model_copy(update={"turns": turns, "turn_count": len(turns)})
    return detail


def _nonneg_int(raw: object) -> int:
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, int) and raw > 0:
        return raw
    if isinstance(raw, float) and raw > 0:
        return int(raw)
    return 0


def extract_session_usage(state: AgentSessionState) -> ChatSessionUsageDto | None:
    """Extract cumulative token & cache metrics from ``working_memory.usage_totals``."""
    memory = state.working_memory if isinstance(state.working_memory, dict) else {}
    raw = memory.get("usage_totals")
    if not isinstance(raw, dict):
        return None
    calls = _nonneg_int(raw.get("calls"))
    input_tokens = _nonneg_int(raw.get("input_tokens"))
    output_tokens = _nonneg_int(raw.get("output_tokens"))
    cached_input_tokens = _nonneg_int(raw.get("cached_input_tokens"))
    reasoning_tokens = _nonneg_int(raw.get("reasoning_tokens"))
    total_tokens = input_tokens + output_tokens
    if calls == 0 and total_tokens == 0 and cached_input_tokens == 0 and reasoning_tokens == 0:
        return None
    cache_hit_rate = (
        round(min(1.0, cached_input_tokens / input_tokens), 4)
        if input_tokens > 0
        else None
    )
    return ChatSessionUsageDto(
        calls=calls,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached_input_tokens,
        reasoning_tokens=reasoning_tokens,
        total_tokens=total_tokens,
        cache_hit_rate=cache_hit_rate,
    )


def build_session_export(
    state: AgentSessionState,
    detail: ChatSessionDetailDto,
    *,
    exported_at: str | None = None,
) -> ChatSessionExportDto:
    """Build the export contract from the projected session detail.

    Turns come from the projected DTO; the raw state is consulted only to drop
    hidden context-compaction anchors (whose payload is not part of the public
    DTO) and read cumulative token usage totals, so compaction summaries and
    prompts never leave the server.
    """
    sanitized = sanitize_session_detail_for_public(state, detail)
    visible = [turn for turn in visible_turns(state.turns) if not is_compaction_turn(turn)]
    return ChatSessionExportDto(
        exported_at=exported_at or export_timestamp(),
        title=build_title(visible),
        usage=extract_session_usage(state),
        session=sanitized,
    )


def _render_usage_lines(usage: ChatSessionUsageDto | None) -> list[str]:
    if usage is None:
        return []
    lines: list[str] = []
    if usage.calls > 0:
        lines.append(f"- LLM calls: {usage.calls}")
    if usage.total_tokens > 0:
        parts = [f"{usage.input_tokens:,} input", f"{usage.output_tokens:,} output"]
        if usage.reasoning_tokens > 0:
            parts.append(f"{usage.reasoning_tokens:,} reasoning")
        lines.append(f"- Tokens: {usage.total_tokens:,} total ({' / '.join(parts)})")
    if usage.cache_hit_rate is not None and usage.input_tokens > 0:
        lines.append(
            f"- Cache hit rate: {usage.cache_hit_rate * 100:.1f}% "
            f"({usage.cached_input_tokens:,} / {usage.input_tokens:,} cached input tokens)"
        )
    return lines


def render_session_markdown(export: ChatSessionExportDto) -> str:
    """Render the projected export as human-readable Markdown."""
    session = export.session
    lines: list[str] = [
        f"# {export.title}",
        "",
        f"- Session ID: `{session.session_id}`",
        f"- Status: `{session.status}`",
        f"- Intent: `{session.intent}`",
        f"- Active subagent: `{session.active_subagent}`",
        f"- Created at: `{session.created_at}`",
        f"- Updated at: `{session.updated_at}`",
        f"- Exported at: `{export.exported_at}`",
        f"- Turns: {session.turn_count}",
        *_render_usage_lines(export.usage),
    ]
    for turn in session.turns:
        lines.extend("")
        lines.extend(_render_turn(turn))
    return "\n".join(lines) + "\n"


def render_json_payload(export: ChatSessionExportDto) -> dict[str, Any]:
    """Serialize the export DTO to a plain JSON-compatible dict."""
    return export.model_dump(mode="json")


def _strip_compaction_steps(turn: ChatHistoryTurnDto) -> ChatHistoryTurnDto:
    filtered = [step for step in turn.steps if not isinstance(step, ChatCompactionStepDto)]
    if len(filtered) == len(turn.steps):
        return turn
    return turn.model_copy(update={"steps": filtered})


def _exportable_turns(
    state: AgentSessionState, detail: ChatSessionDetailDto
) -> list[ChatHistoryTurnDto]:
    visible = visible_turns(state.turns)
    if len(visible) == len(detail.turns):
        return [
            _strip_compaction_steps(dto)
            for dto, turn in zip(detail.turns, visible, strict=True)
            if not is_compaction_turn(turn)
        ]
    # Upstream applied its own visibility rules (e.g. the slim Supabase view),
    # so the two lists cannot be aligned by position. Match by anchor text as
    # a best-effort safeguard so a hidden compaction prompt never leaks.
    hidden_contents = {
        turn.content
        for turn in state.turns
        if is_compaction_turn(turn) and turn.content
    }
    return [
        _strip_compaction_steps(dto)
        for dto in detail.turns
        if not (dto.role == "user" and dto.content in hidden_contents)
    ]


def _format_image_size(size_bytes: int | None) -> str | None:
    if size_bytes is None or size_bytes <= 0:
        return None
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    return f"{max(1, round(size_bytes / 1024))} KB"


def _render_images(images: list[ChatImageAttachmentDto]) -> list[str]:
    rendered: list[str] = []
    for index, image in enumerate(images, start=1):
        label = image.name or f"image-{index}"
        if image.url.lower().startswith("https://"):
            rendered.append(f"- Image: [{label}]({image.url})")
            continue
        details = [part for part in (image.mime_type, _format_image_size(image.size_bytes)) if part]
        suffix = f" ({', '.join(details)})" if details else ""
        rendered.append(f"- Image attachment: `{label}`{suffix}")
    return rendered


def _render_turn(turn: ChatHistoryTurnDto) -> list[str]:
    if turn.role == "tool":
        tool_name = turn.name or "unknown"
        suffix = f" (agent: {turn.agent})" if turn.agent else ""
        lines = [f"## Tool: `{tool_name}`{suffix}"]
    else:
        heading = ROLE_HEADINGS.get(turn.role, turn.role.capitalize())
        lines = [f"## {heading}"]
    content = turn.content.strip("\n")
    if content:
        lines.extend(["", content])
    image_lines = _render_images(turn.images)
    if image_lines:
        lines.extend(["", *image_lines])
    step_lines = _render_steps(turn.steps)
    if step_lines:
        lines.extend(["", "### Steps", "", *step_lines])
    return lines


def _render_steps(steps: list[ChatTurnStepDto]) -> list[str]:
    rendered: list[str] = []
    for step in steps:
        if isinstance(step, ChatToolStepDto):
            agent = step.agent or "unknown"
            rendered.append(f"- Tool `{step.name}` — {step.status} (agent: {agent})")
        elif isinstance(step, ChatTextStepDto):
            agent = step.agent or "agent"
            quoted = "\n".join(f"  > {line}" if line else "  >" for line in step.content.splitlines())
            rendered.append(f"- Intermediate text (agent: {agent}):\n{quoted}")
    return rendered
