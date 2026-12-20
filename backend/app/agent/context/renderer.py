"""Incremental runtime-state rendering for append-only KV-cache-friendly prompts.

Instead of rebuilding a full dynamic JSON block inside the system prompt on
every model call (which invalidates the KV-cache prefix across steps and turns),
``ContextRenderer`` diffs domain-supplied runtime-state snapshots against the
last rendered cursor for each scope and emits compact delta lines::

    runtime_state.<key> has updated:{"...":"..."}

Those lines are persisted once on the triggering ``AgentTurn.payload``
(``context_updates``) and replayed byte-for-byte in later calls without
mutating earlier messages or user-visible turn text.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

from app.agent._logging import get_logger
from app.agent.runtime.session_state import (
    AgentSessionState,
    AgentTurn,
    TurnScope,
    ensure_working_memory_shape,
)
from app.agent.subagents.roster import AgentDefinition

logger = get_logger(__name__)

CONTEXT_UPDATES_KEY = "context_updates"
CONTEXT_SNAPSHOTS_MEMORY_KEY = "_context_snapshots"
COMPACTION_PAYLOAD_KEY = "compaction"
COMPACTION_CONTINUE_PROMPT = "请基于以上压缩后的上下文继续完成当前任务。"

ContextTrigger = Literal["user_turn", "worker_mount", "tool_result"]
ContextSnapshotFn = Callable[..., Mapping[str, Any]]


def compact_json(value: Any) -> str:
    """Deterministic, whitespace-free JSON serialization for stable prefixes."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def format_state_update(key: str, encoded_value: str) -> str:
    """Format one incremental runtime-state update line."""
    return f"runtime_state.{key} has updated:{encoded_value}"


def compaction_metadata(turn: AgentTurn) -> dict[str, Any] | None:
    """Return the compaction metadata dict attached to ``turn``, if any."""
    if not isinstance(turn.payload, dict):
        return None
    raw = turn.payload.get(COMPACTION_PAYLOAD_KEY)
    return raw if isinstance(raw, dict) else None


def is_compaction_turn(turn: AgentTurn) -> bool:
    """Whether ``turn`` is a captured context-compaction message."""
    return compaction_metadata(turn) is not None


def is_completed_compaction_turn(turn: AgentTurn) -> bool:
    """Whether ``turn`` is a completed compaction anchor usable for context slicing."""
    meta = compaction_metadata(turn)
    return meta is not None and meta.get("status", "completed") == "completed"


def latest_compaction_index(turns: Sequence[AgentTurn]) -> int | None:
    """Return the index of the latest completed compaction anchor in ``turns``."""
    for index in range(len(turns) - 1, -1, -1):
        if is_completed_compaction_turn(turns[index]):
            return index
    return None


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _encode_snapshot(raw: Mapping[str, Any]) -> dict[str, str]:
    encoded: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.strip() or _is_empty(value):
            continue
        encoded[key.strip()] = compact_json(value)
    return encoded


def _scope_snapshots(state: AgentSessionState) -> dict[str, dict[str, str]]:
    memory = ensure_working_memory_shape(state.working_memory)
    raw = memory.get(CONTEXT_SNAPSHOTS_MEMORY_KEY)
    if not isinstance(raw, dict):
        raw = {}
        memory[CONTEXT_SNAPSHOTS_MEMORY_KEY] = raw
    return raw


class ContextRenderer:
    """Tracks per-scope rendered state cursors and produces append-only deltas."""

    def __init__(self, snapshot_fn: ContextSnapshotFn | None = None) -> None:
        self._snapshot_fn = snapshot_fn

    def _collect_snapshot(
        self,
        *,
        state: AgentSessionState,
        request: Any,
        subagent: AgentDefinition,
        trigger: ContextTrigger,
    ) -> dict[str, str] | None:
        if self._snapshot_fn is None:
            return {}
        try:
            merged = self._snapshot_fn(
                state=state,
                request=request,
                subagent=subagent,
                trigger=trigger,
            )
            if not isinstance(merged, Mapping):
                logger.warning(
                    "context.snapshot_invalid_type trigger=%s result_type=%s",
                    trigger,
                    type(merged).__name__,
                )
                return None
            return _encode_snapshot(merged)
        except Exception as exc:
            logger.warning(
                "context.snapshot_failed trigger=%s exception_type=%s",
                trigger,
                type(exc).__name__,
            )
            return None

    def capture_updates(
        self,
        *,
        state: AgentSessionState,
        request: Any,
        subagent: AgentDefinition,
        scope: str,
        trigger: ContextTrigger,
    ) -> list[str]:
        """Diff current state against ``scope``'s last cursor and advance the cursor.

        Returns deterministic ``runtime_state.<key> has updated:<json>`` lines
        for keys that are newly present or whose canonical JSON changed, plus
        ``runtime_state.<key> has updated:null`` when a previously rendered key
        is cleared. Snapshot errors degrade to ``[]`` without disturbing the
        previous cursor.
        """
        if self._snapshot_fn is None:
            return []
        current = self._collect_snapshot(
            state=state,
            request=request,
            subagent=subagent,
            trigger=trigger,
        )
        if current is None:
            return []
        snapshots = _scope_snapshots(state)
        previous_raw = snapshots.get(scope)
        previous = previous_raw if isinstance(previous_raw, dict) else {}

        updates: list[str] = []
        for key in sorted(current.keys() | previous.keys()):
            if key not in current:
                updates.append(format_state_update(key, "null"))
            elif previous.get(key) != current[key]:
                updates.append(format_state_update(key, current[key]))
        snapshots[scope] = dict(current)
        return updates

    def fork_for_worker(
        self,
        *,
        parent_state: AgentSessionState,
        worker_state: AgentSessionState,
        request: Any,
        worker_subagent: AgentDefinition,
        parent_scope: str = "conversation",
        worker_scope: str = "worker",
    ) -> list[str]:
        """Fork initial runtime state from the parent into a newly mounted worker.

        When a domain ``snapshot_fn`` is configured, its ``worker_mount`` slice
        is authoritative even when empty (so deliberate domain exclusions such
        as filtering stale ``route`` are never bypassed by falling back to the
        parent cursor). When no ``snapshot_fn`` is configured, the parent
        cursor is inherited directly. The worker's cursor is initialized to the
        forked snapshot so later worker steps only emit newly changed keys.
        """
        parent_snapshots = parent_state.working_memory.get(CONTEXT_SNAPSHOTS_MEMORY_KEY)
        parent_cursor = (
            dict(parent_snapshots.get(parent_scope))
            if isinstance(parent_snapshots, dict) and isinstance(parent_snapshots.get(parent_scope), dict)
            else {}
        )
        if self._snapshot_fn is not None:
            collected = self._collect_snapshot(
                state=worker_state,
                request=request,
                subagent=worker_subagent,
                trigger="worker_mount",
            )
            worker_initial = {} if collected is None else collected
        else:
            worker_initial = dict(parent_cursor)

        worker_snapshots = _scope_snapshots(worker_state)
        worker_snapshots[worker_scope] = dict(worker_initial)
        return [
            format_state_update(key, worker_initial[key])
            for key in sorted(worker_initial)
        ]

    def capture_compaction(
        self,
        *,
        state: AgentSessionState,
        scope: TurnScope,
        summary: str,
        compaction_id: str,
        tokens_before: int | None = None,
        context_limit: int | None = None,
        threshold_ratio: float | None = None,
        worker_run_id: str | None = None,
        status: Literal["completed", "failed"] = "completed",
        error: str | None = None,
    ) -> AgentTurn:
        """Capture a compaction reset turn reusing ``scope``'s existing rendered state.

        Mirrors ``fork_for_worker``: instead of recomputing domain snapshots,
        it carries forward the scope's already-rendered ``_context_snapshots``
        cursor onto the new anchor so Layer 3 stays intact after Layer 2 resets
        to the compacted assistant summary.
        """
        meta: dict[str, Any] = {"id": compaction_id, "status": status}
        if tokens_before is not None:
            meta["tokens_before"] = int(tokens_before)
        if context_limit is not None:
            meta["context_limit"] = int(context_limit)
        if threshold_ratio is not None:
            meta["threshold_ratio"] = float(threshold_ratio)
        if error:
            meta["error"] = error

        payload: dict[str, Any] = {COMPACTION_PAYLOAD_KEY: meta}
        if status == "completed":
            raw = _scope_snapshots(state).get(scope)
            baseline = dict(raw) if isinstance(raw, dict) else {}
            baseline_updates = [format_state_update(key, baseline[key]) for key in sorted(baseline)]
            if baseline_updates:
                payload[CONTEXT_UPDATES_KEY] = baseline_updates

        return AgentTurn(
            role="assistant",
            content=summary.strip() if status == "completed" else "",
            agent=state.active_subagent,
            worker_run_id=worker_run_id,
            scope=scope,
            payload=payload,
        )


__all__ = [
    "COMPACTION_CONTINUE_PROMPT",
    "COMPACTION_PAYLOAD_KEY",
    "CONTEXT_SNAPSHOTS_MEMORY_KEY",
    "CONTEXT_UPDATES_KEY",
    "ContextRenderer",
    "ContextSnapshotFn",
    "ContextTrigger",
    "compact_json",
    "compaction_metadata",
    "format_state_update",
    "is_compaction_turn",
    "is_completed_compaction_turn",
    "latest_compaction_index",
]
