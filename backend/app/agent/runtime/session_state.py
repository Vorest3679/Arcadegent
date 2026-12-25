"""Runtime session models and helpers for multi-turn ReAct execution."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hmac
from typing import Any, Literal

from app.agent.skills.execution import SkillExecution

TurnRole = Literal["user", "assistant", "tool"]
TurnScope = Literal["conversation", "worker"]
SessionStatus = Literal["idle", "running", "completed", "failed"]


class SessionOwnershipError(RuntimeError):
    """Raised when a request tries to mutate a session owned by another client."""

    def __init__(self, session_id: str) -> None:
        super().__init__(f"session '{session_id}' is not available for this client")
        self.session_id = session_id


def _utc_now_iso() -> str:
    """Generate UTC ISO8601 timestamp used by chat session snapshots."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class AgentTurn:
    """One persisted turn item for model context reconstruction."""

    role: TurnRole
    content: str
    agent: str | None = None
    name: str | None = None
    call_id: str | None = None
    worker_run_id: str | None = None
    scope: TurnScope = "conversation"
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_utc_now_iso)


@dataclass
class AgentSessionState:
    """Session-level execution state and memory."""

    session_id: str
    client_id: str | None = None
    turn_index: int = 0
    active_subagent: str = "main_agent"
    intent: str = "search"
    status: SessionStatus = "idle"
    last_error: str | None = None
    turns: list[AgentTurn] = field(default_factory=list)
    working_memory: dict[str, Any] = field(default_factory=dict)
    previous_response_id: str | None = None
    skill_execution: SkillExecution = field(default_factory=SkillExecution, repr=False, compare=False)
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)


def ensure_working_memory_shape(memory: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize working memory into the phase-1 hub layout.
    This allows flexible schema evolution while ensuring the expected sub-keys exist for easier access.
    """
    normalized = memory if isinstance(memory, dict) else {}
    artifacts = normalized.get("artifacts")
    if not isinstance(artifacts, dict):
        artifacts = {}
    normalized["artifacts"] = artifacts

    worker_runs = normalized.get("worker_runs")
    if not isinstance(worker_runs, list):
        worker_runs = []
    normalized["worker_runs"] = [item for item in worker_runs if isinstance(item, dict)]
    return normalized


# Working-memory keys owned by the kernel. Lifecycle hooks may write any other
# key (domain memory) but never these.
REASONING_EFFORT_MEMORY_KEY = "reasoning_effort"
DEFAULT_REASONING_EFFORT = "medium"
REASONING_EFFORT_VALUES: tuple[str, ...] = ("none", "medium")
IMAGE_REPLAY_MEMORY_KEY = "image_replay"

KERNEL_MEMORY_KEYS: tuple[str, ...] = (
    "reply",
    "last_error",
    "usage_totals",
    "worker_runs",
    "_context_snapshots",
    REASONING_EFFORT_MEMORY_KEY,
    IMAGE_REPLAY_MEMORY_KEY,
)


def reasoning_effort_from_memory(memory: dict[str, Any] | None) -> str | None:
    """Return the session's thinking effort, or ``None`` when never selected.

    ``None`` keeps agent-level YAML defaults in control for callers that do not
    use the chat facade; chat requests always resolve a concrete value.
    """
    if not isinstance(memory, dict):
        return None
    value = memory.get(REASONING_EFFORT_MEMORY_KEY)
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return normalized if normalized in REASONING_EFFORT_VALUES else None


def set_reasoning_effort(memory: dict[str, Any], effort: str) -> None:
    """Store a normalized effort for later turns and worker forks."""
    normalized = effort.strip().lower()
    if normalized not in REASONING_EFFORT_VALUES:
        raise ValueError("unsupported_reasoning_effort")
    memory[REASONING_EFFORT_MEMORY_KEY] = normalized


def reset_turn_scratch(memory: dict[str, Any] | None) -> dict[str, Any]:
    """Clear kernel-owned per-turn keys before a new turn starts.

    ``reply`` ends the turn once a concluding tool sets it and ``last_error``
    marks the latest tool failure, so neither may leak into the next turn.
    """
    normalized = ensure_working_memory_shape(memory)
    normalized.pop("reply", None)
    normalized.pop("last_error", None)
    return normalized


def get_working_memory_artifact(memory: dict[str, Any] | None, key: str) -> Any:
    normalized = ensure_working_memory_shape(memory)
    artifacts = normalized["artifacts"]
    if key in artifacts:
        return artifacts.get(key)
    return normalized.get(key)


def set_working_memory_artifact(
    memory: dict[str, Any] | None,
    key: str,
    value: Any,
    *,
    turn_index: int | None = None,
    display: bool | None = None,
    scope: str | None = None,
    promote: bool | None = None,
    status: str | None = None,
    invalidates: tuple[str, ...] | None = None,
    source_run_id: str | None = None,
) -> None:
    """Write one artifact and, when a turn is given, its display metadata.

    ``display``/``scope``/``promote``/``invalidates`` are optional so direct
    domain writes keep the flags an earlier :class:`ArtifactSink` application
    recorded. Passing ``status=None`` clears a previous ``partial`` mark;
    workers set it when promotion happens before they fail. ``source_run_id``
    records which worker run promoted the value; a parent-produced write passes
    ``None`` (the default) and clears a previous promotion origin.
    """
    normalized = ensure_working_memory_shape(memory)
    normalized["artifacts"][key] = deepcopy(value)
    if turn_index is not None:
        meta = normalized.get("artifact_meta")
        if not isinstance(meta, dict):
            meta = {}
            normalized["artifact_meta"] = meta
        previous = meta.get(key) if isinstance(meta.get(key), dict) else {}
        entry = dict(previous)
        entry["turn_index"] = turn_index
        entry["updated_at"] = _utc_now_iso()
        if display is not None:
            entry["display"] = display
        if scope is not None:
            entry["scope"] = scope
        if promote is not None:
            entry["promote"] = promote
        if status is None:
            entry.pop("status", None)
        else:
            entry["status"] = status
        if invalidates is not None:
            if invalidates:
                entry["invalidates"] = list(invalidates)
            else:
                entry.pop("invalidates", None)
        if source_run_id is None:
            entry.pop("source_run_id", None)
        else:
            entry["source_run_id"] = source_run_id
        meta[key] = entry


def append_worker_run(memory: dict[str, Any] | None, run: dict[str, Any], *, max_entries: int = 20) -> None:
    normalized = ensure_working_memory_shape(memory)
    worker_runs = normalized["worker_runs"]
    worker_runs.append(deepcopy(run))
    if len(worker_runs) > max_entries:
        del worker_runs[:-max_entries]


def state_to_dict(state: AgentSessionState) -> dict[str, Any]:
    """Serialize a runtime state to the legacy local JSON shape.

    Kept for migration scripts and any future export use.
    """
    return {
        "session_id": state.session_id,
        "client_id": state.client_id,
        "turn_index": state.turn_index,
        "active_subagent": state.active_subagent,
        "intent": state.intent,
        "status": state.status,
        "last_error": state.last_error,
        "turns": [
            {
                "role": turn.role,
                "content": turn.content,
                "agent": turn.agent,
                "name": turn.name,
                "call_id": turn.call_id,
                "worker_run_id": turn.worker_run_id,
                "scope": turn.scope,
                "payload": turn.payload,
                "created_at": turn.created_at,
            }
            for turn in state.turns
        ],
        "working_memory": ensure_working_memory_shape(state.working_memory),
        "previous_response_id": state.previous_response_id,
        "created_at": state.created_at,
        "updated_at": state.updated_at,
    }


def state_from_dict(raw: object) -> AgentSessionState | None:
    """Deserialize a runtime state from the legacy local JSON shape."""
    if not isinstance(raw, dict):
        return None
    session_id = raw.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return None
    turns_raw = raw.get("turns")
    turns: list[AgentTurn] = []
    if isinstance(turns_raw, list):
        for item in turns_raw:
            turn = _turn_from_dict(item)
            if turn is not None:
                turns.append(turn)
    working_memory = ensure_working_memory_shape(raw.get("working_memory"))
    return AgentSessionState(
        session_id=session_id,
        client_id=raw.get("client_id") if isinstance(raw.get("client_id"), str) else None,
        turn_index=_coerce_int(raw.get("turn_index"), default=0),
        active_subagent=_coerce_active_agent(raw.get("active_subagent"), default="main_agent"),
        intent=_coerce_str(raw.get("intent"), default="search"),
        status=_coerce_status(raw.get("status"), default="completed" if turns else "idle"),
        last_error=raw.get("last_error") if isinstance(raw.get("last_error"), str) else None,
        turns=turns,
        working_memory=working_memory,
        previous_response_id=raw.get("previous_response_id")
        if isinstance(raw.get("previous_response_id"), str)
        else None,
        created_at=_coerce_str(raw.get("created_at"), default=_utc_now_iso()),
        updated_at=_coerce_str(raw.get("updated_at"), default=_utc_now_iso()),
    )


def _turn_from_dict(raw: object) -> AgentTurn | None:
    if not isinstance(raw, dict):
        return None
    role = raw.get("role")
    content = raw.get("content")
    if role not in {"user", "assistant", "tool"} or not isinstance(content, str):
        return None
    payload = raw.get("payload")
    return AgentTurn(
        role=role,
        content=content,
        agent=raw.get("agent") if isinstance(raw.get("agent"), str) else None,
        name=raw.get("name") if isinstance(raw.get("name"), str) else None,
        call_id=raw.get("call_id") if isinstance(raw.get("call_id"), str) else None,
        worker_run_id=raw.get("worker_run_id") if isinstance(raw.get("worker_run_id"), str) else None,
        scope=raw.get("scope") if raw.get("scope") in {"conversation", "worker"} else "conversation",
        payload=payload if isinstance(payload, dict) else {},
        created_at=_coerce_str(raw.get("created_at"), default=_utc_now_iso()),
    )


def _coerce_int(raw: object, *, default: int) -> int:
    if isinstance(raw, bool):
        return int(raw)
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw)
        except ValueError:
            return default
    return default


def _coerce_str(raw: object, *, default: str) -> str:
    if isinstance(raw, str) and raw:
        return raw
    return default


def _coerce_status(raw: object, *, default: SessionStatus) -> SessionStatus:
    if raw in {"idle", "running", "completed", "failed"}:
        return raw
    return default


def _coerce_active_agent(raw: object, *, default: str) -> str:
    if not isinstance(raw, str) or not raw:
        return default
    mapping = {
        "intent_router": "main_agent",
        "summary_agent": "main_agent",
        "search_agent": "search_worker",
        "navigation_agent": "navigation_worker",
    }
    return mapping.get(raw, raw)


def client_can_access(owner_id: str | None, client_id: str | None) -> bool:
    """Single-session access: require non-empty matching owner and client ids."""
    if not owner_id or not client_id:
        return False
    return hmac.compare_digest(owner_id.encode("utf-8"), client_id.encode("utf-8"))


def client_matches_list_scope(owner_id: str | None, client_id: str | None) -> bool:
    """History lists only show sessions explicitly owned by the authenticated client."""
    if not owner_id or not client_id:
        return False
    return hmac.compare_digest(owner_id.encode("utf-8"), client_id.encode("utf-8"))
