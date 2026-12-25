"""Protocol DTOs for client-managed (local-first) chat sessions."""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.runtime.session_state import (
    AgentSessionState,
    AgentTurn,
    ensure_working_memory_shape,
)
from app.protocol.messages import (
    ChatRoleType,
    ChatSessionDetailDto,
    ChatSessionStatusType,
    ChatSessionSummaryDto,
)

SAFE_SESSION_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
DEFAULT_CLIENT_SNAPSHOT_MAX_BYTES = 12 * 1024 * 1024
DEFAULT_CLIENT_SNAPSHOT_MAX_TURNS = 2000
DEFAULT_CLIENT_CHECKPOINT_TTL_SECONDS = 900.0
DEFAULT_CLIENT_CHECKPOINT_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_CLIENT_CHECKPOINT_MAX_ENTRY_BYTES = 20 * 1024 * 1024

SessionStorageMode = Literal["client", "memory", "supabase"]


class SnapshotValidationError(ValueError):
    """Structured validation error raised for oversized or invalid client snapshots."""

    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ClientSessionTurnSnapshot(BaseModel):
    """Validated turn entry submitted by a browser-stored session snapshot.

    Unknown fields are ignored so snapshots saved by an older or newer deploy
    remain forward- and backward-compatible across commits.
    """

    model_config = ConfigDict(extra="ignore")

    role: ChatRoleType
    content: str
    agent: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=128)
    call_id: str | None = Field(default=None, max_length=128)
    worker_run_id: str | None = Field(default=None, max_length=128)
    scope: Literal["conversation", "worker"] = "conversation"
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(min_length=1, max_length=64)


class ClientSessionStateSnapshot(BaseModel):
    """Validated runtime state snapshot submitted by a client-storage browser.

    Unknown fields are ignored so existing browser snapshots stay readable and
    continuable across backend upgrades or rollbacks.
    """

    model_config = ConfigDict(extra="ignore")

    session_id: str = Field(min_length=1, max_length=64, pattern=SAFE_SESSION_ID_PATTERN)
    # Accepted for round-trip compatibility, always overwritten with the server-verified owner.
    client_id: str | None = Field(default=None, max_length=64)
    turn_index: int = Field(default=0, ge=0)
    active_subagent: str = Field(default="main_agent", min_length=1, max_length=64)
    intent: str = Field(default="search", min_length=1, max_length=32)
    status: ChatSessionStatusType = "idle"
    last_error: str | None = None
    turns: list[ClientSessionTurnSnapshot] = Field(default_factory=list)
    working_memory: dict[str, Any] = Field(default_factory=dict)
    previous_response_id: str | None = Field(default=None, max_length=256)
    created_at: str = Field(min_length=1, max_length=64)
    updated_at: str = Field(min_length=1, max_length=64)

    def to_agent_state(self, *, client_id: str) -> AgentSessionState:
        """Convert to a fresh runtime state owned exclusively by ``client_id``."""
        return AgentSessionState(
            session_id=self.session_id,
            client_id=client_id,
            turn_index=self.turn_index,
            active_subagent=self.active_subagent,
            intent=self.intent,
            status=self.status,
            last_error=self.last_error,
            turns=[
                AgentTurn(
                    role=turn.role,
                    content=turn.content,
                    agent=turn.agent,
                    name=turn.name,
                    call_id=turn.call_id,
                    worker_run_id=turn.worker_run_id,
                    scope=turn.scope,
                    payload=dict(turn.payload),
                    created_at=turn.created_at,
                )
                for turn in self.turns
            ],
            working_memory=ensure_working_memory_shape(dict(self.working_memory)),
            previous_response_id=self.previous_response_id,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


def validate_snapshot_limits(
    snapshot: ClientSessionStateSnapshot,
    *,
    expected_session_id: str | None,
    max_bytes: int,
    max_turns: int,
) -> int:
    """Enforce session id match, turn count cap, and serialized byte limit.

    Returns the serialized UTF-8 byte length for safe diagnostic logging.
    """
    if expected_session_id is not None and snapshot.session_id != expected_session_id:
        raise SnapshotValidationError(
            "snapshot_session_id_mismatch",
            "会话快照标识与请求不一致。",
            status_code=422,
        )
    if len(snapshot.turns) > max_turns:
        raise SnapshotValidationError(
            "snapshot_too_many_turns",
            f"会话快照轮次超过上限（最多 {max_turns} 条）。",
            status_code=422,
        )
    serialized = json.dumps(
        snapshot.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    size_bytes = len(serialized)
    if size_bytes > max_bytes:
        raise SnapshotValidationError(
            "snapshot_too_large",
            "会话快照过大，请新建会话后继续。",
            status_code=413,
        )
    return size_bytes


class ClientSessionCheckpointDto(BaseModel):
    """Completed run checkpoint returned to a client-storage browser."""

    session_id: str
    run_id: str
    revision: int = Field(ge=1)
    state: dict[str, Any]
    detail: ChatSessionDetailDto
    summary: ChatSessionSummaryDto


class CapabilitiesResponse(BaseModel):
    """Public deployment capability flags consumed by the browser at startup."""

    session_storage: SessionStorageMode
    llm_configured: bool
    amap_configured: bool
    legacy_import_available: bool = False
