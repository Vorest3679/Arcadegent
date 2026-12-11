"""In-memory session repository for local quickstart and tests."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import threading
from typing import Any

from app.agent.runtime.session_state import (
    AgentSessionState,
    _client_can_access,
    _client_matches_list_scope,
)
from app.protocol.session_dto import ChatSessionSummaryRecord
from app.services.chat.chat_session_summary import summary_record_from_state

EPHEMERAL_SESSION_WARNING = (
    "Sessions are stored in process memory and will be lost when the backend restarts."
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class InMemorySessionStateRepository:
    """Thread-safe in-memory implementation of ``SessionStateRepository``.

    Intended for local quickstart (before Phase 2 client storage) and automated
    tests. All state lives in process memory and is cleared on restart.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._states: dict[str, AgentSessionState] = {}
        self._pins: dict[str, str] = {}

    def health(self) -> dict[str, Any]:
        with self._lock:
            return {
                "backend": "memory",
                "persistent": False,
                "ephemeral": True,
                "rows": len(self._states),
                "warning": EPHEMERAL_SESSION_WARNING,
            }

    def get_or_create_session(self, session_id: str) -> AgentSessionState:
        with self._lock:
            state = self._states.get(session_id)
            if state is None:
                state = AgentSessionState(session_id=session_id)
                self._states[session_id] = state
            return deepcopy(state)

    def get_session(
        self, session_id: str, *, client_id: str | None = None
    ) -> AgentSessionState | None:
        with self._lock:
            state = self._states.get(session_id)
            if state is None:
                return None
            if not _client_can_access(state.client_id, client_id):
                return None
            return deepcopy(state)

    def get_session_for_display(
        self, session_id: str, *, client_id: str | None = None
    ) -> AgentSessionState | None:
        return self.get_session(session_id, client_id=client_id)

    def list_session_summaries(
        self,
        *,
        limit: int = 50,
        client_id: str | None = None,
    ) -> list[ChatSessionSummaryRecord]:
        safe_limit = max(1, min(limit, 200))
        with self._lock:
            states = [
                state
                for state in self._states.values()
                if _client_matches_list_scope(state.client_id, client_id)
            ]
            states.sort(key=lambda s: s.updated_at, reverse=True)
            return [
                summary_record_from_state(state).model_copy(
                    update={"pinned_at": self._pins.get(state.session_id)}
                )
                for state in states[:safe_limit]
            ]

    def delete_session(self, session_id: str, *, client_id: str | None = None) -> bool:
        with self._lock:
            state = self._states.get(session_id)
            if state is None:
                return False
            if not _client_can_access(state.client_id, client_id):
                return False
            del self._states[session_id]
            self._pins.pop(session_id, None)
            return True

    def set_session_pinned(
        self, session_id: str, *, pinned: bool, client_id: str | None = None
    ) -> ChatSessionSummaryRecord | None:
        with self._lock:
            state = self._states.get(session_id)
            if state is None:
                return None
            if not _client_can_access(state.client_id, client_id):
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

    def seed(self, state: AgentSessionState) -> None:
        """Insert a session state directly (test helper)."""
        self.save_session(state)
