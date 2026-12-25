"""KV-cache-friendly context assembly for ReAct runtime turns.

``ContextAssembler`` builds a strictly static ``instructions`` (system prompt)
containing only the base prompt, the active agent's own prompt and its static
available-skills catalog. All dynamic state reaches the model through
append-only ``messages`` (native user/assistant/tool turns plus immutable
``payload["context_updates"]`` deltas captured by :class:`ContextRenderer`).
"""

from __future__ import annotations

import math
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from app.agent.context.prompt_loader import PromptLoader
from app.agent.context.renderer import (
    COMPACTION_CONTINUE_PROMPT,
    CONTEXT_UPDATES_KEY,
    compact_json,
    is_compaction_turn,
    is_completed_compaction_turn,
    latest_compaction_index,
)
from app.agent.runtime.session_state import AgentSessionState, AgentTurn
from app.agent.skills.registry import SkillRegistry
from app.agent.subagents.roster import AgentDefinition


@dataclass(frozen=True)
class BuiltContext:
    """Prepared prompt payload for the provider adapter."""

    instructions: str
    messages: list[dict[str, Any]]


# Tool results are pruned for model input only; stored turns and artifacts keep
# the full output. Oversized text keeps its head and tail (closing rows/braces)
# and marks the elided middle, counted in Unicode code points.
_TOOL_MESSAGE_CHAR_BUDGET = 8192
_TOOL_MESSAGE_HEAD_CHARS = 4096
_TOOL_MESSAGE_TAIL_CHARS = 1024


def _prune_text(text: str) -> str:
    """``text`` when within budget; otherwise head + omission marker + tail."""
    if len(text) <= _TOOL_MESSAGE_CHAR_BUDGET:
        return text
    head = text[:_TOOL_MESSAGE_HEAD_CHARS]
    tail = text[-_TOOL_MESSAGE_TAIL_CHARS:]
    omitted = len(text) - _TOOL_MESSAGE_HEAD_CHARS - _TOOL_MESSAGE_TAIL_CHARS
    return f"{head}\n…[omitted {omitted} chars, full result stored in the session]…\n{tail}"


def _bounded_text(text: str) -> str:
    return _prune_text(text)


_UPDATE_PREFIX = "runtime_state."
_UPDATE_MARKER = " has updated:"


def _parse_state_update(line: str) -> tuple[str, str] | None:
    if not line.startswith(_UPDATE_PREFIX):
        return None
    rest = line[len(_UPDATE_PREFIX) :]
    key, sep, value = rest.partition(_UPDATE_MARKER)
    if not sep or not key.strip():
        return None
    return key.strip(), value


def _carried_state_updates(
    dropped_turns: list[AgentTurn],
    first_kept_turn: AgentTurn | None,
) -> list[str]:
    """Re-emit still-active state keys whose updates were pruned out of the window.

    Computed purely from ``dropped_turns`` so the carried prefix on the first
    kept user turn stays byte-identical across every step within a chunked
    pruning plateau (preserving KV-cache prefix stability).
    """
    if not dropped_turns:
        return []
    active: dict[str, str] = {}
    for turn in dropped_turns:
        for line in _extract_context_updates(turn):
            parsed = _parse_state_update(line)
            if parsed is None:
                continue
            key, value = parsed
            if value == "null":
                active.pop(key, None)
            else:
                active[key] = line
    if not active:
        return []
    first_kept_keys: set[str] = set()
    if first_kept_turn is not None:
        for line in _extract_context_updates(first_kept_turn):
            parsed = _parse_state_update(line)
            if parsed is not None:
                first_kept_keys.add(parsed[0])
    return [active[key] for key in sorted(active) if key not in first_kept_keys]


def _extract_context_updates(turn: AgentTurn) -> list[str]:
    if not isinstance(turn.payload, dict):
        return []
    raw = turn.payload.get(CONTEXT_UPDATES_KEY)
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, str) and item.strip()]


def _extract_turn_images(turn: AgentTurn) -> list[dict[str, Any]]:
    if not isinstance(turn.payload, dict):
        return []
    if turn.payload.get("images_excluded_from_context"):
        return []
    raw = turn.payload.get("images")
    if not isinstance(raw, list):
        return []
    images: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if isinstance(url, str) and url.strip():
            images.append(item)
    return images


class ContextAssembler:
    """Assemble static system instructions and append-only model messages."""

    def __init__(
        self,
        *,
        prompt_loader: PromptLoader,
        history_turn_limit: int | None = None,
        history_prune_target: int | None = None,
        skill_registry: SkillRegistry | None = None,
    ) -> None:
        self._prompt_loader = prompt_loader
        self._skill_registry = skill_registry
        if history_turn_limit is None:
            self._history_turn_limit: int | None = None
            self._history_prune_target: int | None = None
        else:
            self._history_turn_limit = max(4, history_turn_limit)
            if history_prune_target is None:
                default_target = max(4, self._history_turn_limit // 2)
                self._history_prune_target = min(default_target, self._history_turn_limit)
            else:
                self._history_prune_target = max(4, min(history_prune_target, self._history_turn_limit))

    def build(
        self,
        *,
        session_state: AgentSessionState,
        request: Any,
        subagent: AgentDefinition,
    ) -> BuiltContext:
        _ = request
        instructions = self._build_static_instructions(subagent)
        turn_scope = "conversation" if subagent.role == "entry" else "worker"
        # Each agent sees only its own scope's turns. A worker's inner calls
        # reach the entry agent through its tool envelope and context_updates.
        dropped_turns, history_turns = self._partition_turns(session_state.turns, scope=turn_scope)
        starts_with_compaction = bool(history_turns) and is_completed_compaction_turn(history_turns[0])
        if starts_with_compaction:
            anchor = history_turns[0]
            rest = history_turns[1:]
            messages = self._compaction_anchor_messages(anchor, needs_continue=not rest or rest[0].role != "user")
            messages.extend(self._to_model_message(turn) for turn in rest)
            return BuiltContext(instructions=instructions, messages=messages)

        carried = _carried_state_updates(dropped_turns, history_turns[0] if history_turns else None)
        messages = [
            self._to_model_message(turn, extra_updates=carried if index == 0 else ())
            for index, turn in enumerate(history_turns)
        ]
        return BuiltContext(instructions=instructions, messages=messages)

    @staticmethod
    def _compaction_anchor_messages(anchor: AgentTurn, *, needs_continue: bool) -> list[dict[str, Any]]:
        """Project a compaction reset: Layer-3 state preface + Layer-2 assistant summary."""
        updates = _extract_context_updates(anchor)
        preface = (
            "[context_updates]\n" + "\n".join(updates) + "\n\n[context_compaction]"
            if updates
            else "[context_compaction]"
        )
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": preface},
            {"role": "assistant", "content": "[compacted_conversation_history]\n" + anchor.content},
        ]
        if needs_continue:
            messages.append({"role": "user", "content": COMPACTION_CONTINUE_PROMPT})
        return messages

    def _build_static_instructions(self, subagent: AgentDefinition) -> str:
        """Build a 100% static system prompt for ``subagent`` (prefix-cacheable).

        Only includes ``base_prompt``, ``subagent``'s own prompt (an entry
        agent never loads worker prompts) and ``subagent``'s sorted available
        skill catalog.
        """
        parts = [
            self._prompt_loader.base_prompt().strip(),
            self._prompt_loader.agent_prompt(subagent).strip(),
        ]
        skills_block = self._build_skills_catalog_block(subagent.name)
        if skills_block:
            parts.append(skills_block)
        return "\n\n".join(part for part in parts if part)

    def _build_skills_catalog_block(self, agent_name: str) -> str:
        if self._skill_registry is None:
            return ""
        skills = self._skill_registry.list_skills(agent_name=agent_name)
        if not skills:
            return ""
        ordered = sorted(skills, key=lambda item: str(item.get("name") or ""))
        return "Available skills (JSON):\n" + compact_json(ordered)

    def _partition_turns(self, turns: list[AgentTurn], *, scope: str) -> tuple[list[AgentTurn], list[AgentTurn]]:
        """Partition scoped turns into ``(dropped, kept)``.

        When a completed compaction message captured by ``ContextRenderer`` is
        present, context assembly always anchors at that latest compaction turn
        (everything before it is dropped from model input while remaining in
        stored session history). Optional ``history_turn_limit`` chunked pruning
        applies only when explicitly configured.
        """
        scoped_turns: list[AgentTurn] = []
        for index, turn in enumerate(turns):
            if turn.scope != scope or not self._is_context_evidence(turn):
                continue
            following = turns[index + 1] if index + 1 < len(turns) else None
            if self._is_legacy_final_evidence(turn, following):
                continue
            scoped_turns.append(turn)

        compaction_idx = latest_compaction_index(scoped_turns)
        dropped_prefix: list[AgentTurn] = []
        if compaction_idx is not None:
            dropped_prefix = scoped_turns[:compaction_idx]
            scoped_turns = scoped_turns[compaction_idx:]

        if self._history_turn_limit is None or len(scoped_turns) <= self._history_turn_limit:
            return dropped_prefix, scoped_turns

        assert self._history_prune_target is not None
        stride = max(1, self._history_turn_limit - self._history_prune_target)
        overflow = len(scoped_turns) - self._history_turn_limit
        start = math.ceil(overflow / stride) * stride
        start = min(start, len(scoped_turns) - 1)
        while start > 0 and scoped_turns[start].role != "user":
            start -= 1
        return [*dropped_prefix, *scoped_turns[:start]], scoped_turns[start:]

    def _tail_turns(self, turns: list[AgentTurn], *, scope: str) -> list[AgentTurn]:
        """Return only the retained tail window for ``scope``."""
        return self._partition_turns(turns, scope=scope)[1]

    @staticmethod
    def _is_context_evidence(turn: AgentTurn) -> bool:
        """Decide whether a stored turn belongs in the model message history.

        Failed model calls and failed compaction attempts carry no usable
        history. A model call whose text became the run's final reply is also
        represented by the dedicated final assistant turn; replaying its
        evidence would duplicate the same text in the next request.
        """
        if is_compaction_turn(turn):
            return is_completed_compaction_turn(turn)
        model = turn.payload.get("model") if isinstance(turn.payload, dict) else None
        if not isinstance(model, dict):
            return True
        return not model.get("error") and not model.get("final_reply")

    @staticmethod
    def _is_legacy_final_evidence(turn: AgentTurn, following: AgentTurn | None) -> bool:
        """Drop a final-reply duplicate persisted before the ``final_reply`` marker.

        Older sessions store the same text in a model-evidence turn and in the
        immediately following final assistant turn. Only that exact pair is
        skipped; evidence with tool calls stays for protocol pairing.
        """
        if turn.role != "assistant" or turn.scope != "conversation" or following is None:
            return False
        model = turn.payload.get("model") if isinstance(turn.payload, dict) else None
        if not isinstance(model, dict) or model.get("error") or model.get("tool_calls"):
            return False
        if not turn.content.strip():
            return False
        return (
            following.role == "assistant"
            and following.scope == turn.scope
            and isinstance(following.payload, dict)
            and following.payload.get("final") is True
            and following.content.strip() == turn.content.strip()
        )

    def _to_model_message(
        self,
        turn: AgentTurn,
        *,
        extra_updates: list[str] | tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Project one stored turn into a provider message with ``[context_updates]``."""
        updates = [*extra_updates, *_extract_context_updates(turn)]
        if turn.role == "tool":
            # Skill bodies already enforce SkillRegistry byte budgets; do not
            # slice a loaded skill in half at the generic 8192-char tool cap.
            content = turn.content if turn.name == "read_skill" else _bounded_text(turn.content)
            if updates:
                content = f"{content}\n\n[context_updates]\n" + "\n".join(updates)
            payload: dict[str, Any] = {
                "role": "tool",
                "content": content,
            }
            if turn.name:
                payload["name"] = turn.name
            if turn.call_id:
                payload["tool_call_id"] = turn.call_id
            return payload

        if turn.role == "user":
            content = turn.content
            excluded_images = (
                isinstance(turn.payload, dict)
                and bool(turn.payload.get("images_excluded_from_context"))
                and bool(turn.payload.get("images"))
            )
            if excluded_images and not content.strip():
                content = "[用户本轮发送的图片未能被当前模型读取，已从后续上下文省略]"
            if updates:
                prefix = "[context_updates]\n" + "\n".join(updates)
                content = f"{prefix}\n\n{content}" if content else prefix
            images = _extract_turn_images(turn)
            if not images:
                return {"role": "user", "content": content}
            parts: list[dict[str, Any]] = []
            if content:
                parts.append({"type": "text", "text": content})
            for image in images:
                parts.append({"type": "image_url", "image_url": {"url": image["url"]}})
            return {"role": "user", "content": parts}

        message: dict[str, Any] = {"role": turn.role, "content": turn.content}
        if turn.role == "assistant" and isinstance(turn.payload, dict):
            model_meta = turn.payload.get("model")
            transcript = model_meta.get("transcript") if isinstance(model_meta, dict) else None
            if isinstance(transcript, dict):
                chat_message = transcript.get("chat_message")
                if isinstance(chat_message, dict):
                    message["chat_message"] = deepcopy(chat_message)
                responses_output = transcript.get("responses_output")
                if isinstance(responses_output, list):
                    message["responses_output"] = deepcopy(responses_output)
        return message


__all__ = ["BuiltContext", "ContextAssembler"]
