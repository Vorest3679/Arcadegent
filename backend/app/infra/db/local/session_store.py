"""In-memory session repository for local quickstart and tests."""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
import threading
from typing import Any

from app.agent.runtime.session_state import (
    AgentSessionState,
    client_can_access,
    client_matches_list_scope,
)
from app.protocol.session_dto import ChatSessionSummaryRecord
from app.services.chat.chat_session_summary import summary_record_from_state

DEFAULT_MAX_SESSIONS = 256
EPHEMERAL_SESSION_WARNING = (
    "Sessions are stored in process memory (local quickstart only) and will be lost when the backend restarts."
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class InMemorySessionStateRepository:
    """Thread-safe bounded LRU in-memory implementation of ``SessionStateRepository``.

    Intended for local quickstart (before Phase 2 client storage) and automated
    tests — not for public or long-running deployments. All state lives in
    process memory, evicts least-recently-used sessions beyond ``max_sessions``,
    and is cleared on restart.
    """

    def __init__(self, *, max_sessions: int = DEFAULT_MAX_SESSIONS) -> None:
        if max_sessions < 1:
            raise ValueError("max_sessions must be >= 1")
        self._lock = threading.RLock()
        self._max_sessions = max_sessions
        self._states: dict[str, AgentSessionState] = {}
        self._lru: OrderedDict[str, None] = OrderedDict()
        self._pins: dict[str, str] = {}

    def _touch(self, session_id: str) -> None:
        self._lru[session_id] = None
        self._lru.move_to_end(session_id)

    def _evict_if_needed(self) -> None:
        while len(self._states) > self._max_sessions and self._lru:
            evicted_id, _ = self._lru.popitem(last=False)
            self._states.pop(evicted_id, None)
            self._pins.pop(evicted_id, None)

    def health(self) -> dict[str, Any]:
        with self._lock:
            return {
                "backend": "memory",
                "persistent": False,
                "ephemeral": True,
                "rows": len(self._states),
                "max_sessions": self._max_sessions,
                "warning": EPHEMERAL_SESSION_WARNING,
            }

    def get_or_create_session(self, session_id: str) -> AgentSessionState:
        with self._lock:
            state = self._states.get(session_id)
            if state is None:
                state = AgentSessionState(session_id=session_id)
                self._states[session_id] = state
                self._touch(session_id)
                self._evict_if_needed()
            else:
                self._touch(session_id)
            return deepcopy(state)

    def get_session_unscoped(self, session_id: str) -> AgentSessionState | None:
        with self._lock:
            state = self._states.get(session_id)
            if state is None:
                return None
            self._touch(session_id)
            return deepcopy(state)

    def get_session(
        self, session_id: str, *, client_id: str
    ) -> AgentSessionState | None:
        if not client_id:
            return None
        with self._lock:
            state = self._states.get(session_id)
            if state is None:
                return None
            if not client_can_access(state.client_id, client_id):
                return None
            self._touch(session_id)
            return deepcopy(state)

    def get_session_for_display(
        self, session_id: str, *, client_id: str
    ) -> AgentSessionState | None:
        return self.get_session(session_id, client_id=client_id)

    def list_session_summaries(
        self,
        *,
        limit: int = 50,
        client_id: str,
    ) -> list[ChatSessionSummaryRecord]:
        if not client_id:
            return []
        safe_limit = max(1, min(limit, 200))
        with self._lock:
            states = [
                state
                for state in self._states.values()
                if client_matches_list_scope(state.client_id, client_id)
            ]
            states.sort(key=lambda s: s.updated_at, reverse=True)
            return [
                summary_record_from_state(state).model_copy(
                    update={"pinned_at": self._pins.get(state.session_id)}
                )
                for state in states[:safe_limit]
            ]

    def delete_session(self, session_id: str, *, client_id: str) -> bool:
        if not client_id:
            return False
        with self._lock:
            state = self._states.get(session_id)
            if state is None:
                return False
            if not client_can_access(state.client_id, client_id):
                return False
            del self._states[session_id]
            self._lru.pop(session_id, None)
            self._pins.pop(session_id, None)
            return True

    def set_session_pinned(
        self, session_id: str, *, pinned: bool, client_id: str
    ) -> ChatSessionSummaryRecord | None:
        if not client_id:
            return None
        with self._lock:
            state = self._states.get(session_id)
            if state is None:
                return None
            if not client_can_access(state.client_id, client_id):
                return None
            pinned_at = _utc_now_iso() if pinned else None
            if pinned_at is None:
                self._pins.pop(session_id, None)
            else:
                self._pins[session_id] = pinned_at
            return summary_record_from_state(state).model_copy(
                update={"pinned_at": pinned_at}
            )

    def save_session(self, state: AgentSessionState) -> None:
        with self._lock:
            self._states[state.session_id] = deepcopy(state)
            self._touch(state.session_id)
            self._evict_if_needed()

    def seed(self, state: AgentSessionState) -> None:
        """Insert a session state directly (test helper)."""
        self.save_session(state)
