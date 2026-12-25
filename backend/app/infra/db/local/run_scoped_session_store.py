"""Run-scoped in-memory session repository with TTL checkpoint cache.

Used when ``SESSION_STORAGE=client``: each active run keeps its working state in
memory only for the duration of the run. Once the run reaches a terminal state
(completed, failed, or cancelled), the state is evicted from the active map and
stored as a bounded, TTL-expiring checkpoint for the browser to retrieve and
persist into IndexedDB.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
import json
import threading
import time
from typing import Any

from app.agent.runtime.session_state import (
    AgentSessionState,
    client_can_access,
    state_to_dict,
)
from app.infra.observability.logger import get_logger, log_ref
from app.protocol.client_session import (
    DEFAULT_CLIENT_CHECKPOINT_MAX_BYTES,
    DEFAULT_CLIENT_CHECKPOINT_MAX_ENTRY_BYTES,
    DEFAULT_CLIENT_CHECKPOINT_TTL_SECONDS,
    ClientSessionCheckpointDto,
)
from app.protocol.messages import ChatSessionDetailDto, ChatSessionSummaryDto
from app.protocol.session_dto import ChatSessionSummaryRecord

logger = get_logger(__name__)

CheckpointRemovedCallback = Callable[[str, str], None]


@dataclass(frozen=True)
class _CheckpointEntry:
    session_id: str
    run_id: str
    client_id: str
    checkpoint: ClientSessionCheckpointDto
    size_bytes: int
    expires_at: float


def _estimate_checkpoint_bytes(checkpoint: ClientSessionCheckpointDto) -> int:
    encoded = json.dumps(
        checkpoint.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return len(encoded)


class RunScopedSessionStore:
    """Thread-safe run-scoped implementation of ``SessionStateRepository``.

    ``ReactRuntime`` only interacts through ``get_or_create_session`` and
    ``save_session``, which read and write the active run slot. Completed runs
    are promoted to ``_checkpoints`` and bounded by TTL, total bytes, and a
    per-entry byte ceiling. Ownership is tracked per ``(session_id, run_id)``.
    """

    def __init__(
        self,
        *,
        checkpoint_ttl_seconds: float = DEFAULT_CLIENT_CHECKPOINT_TTL_SECONDS,
        checkpoint_max_bytes: int = DEFAULT_CLIENT_CHECKPOINT_MAX_BYTES,
        checkpoint_max_entry_bytes: int | None = None,
        clock: Callable[[], float] | None = None,
        on_checkpoint_removed: CheckpointRemovedCallback | None = None,
    ) -> None:
        if checkpoint_ttl_seconds <= 0:
            raise ValueError("checkpoint_ttl_seconds must be > 0")
        if checkpoint_max_bytes < 1024:
            raise ValueError("checkpoint_max_bytes must be >= 1024")
        resolved_entry_cap = (
            min(DEFAULT_CLIENT_CHECKPOINT_MAX_ENTRY_BYTES, checkpoint_max_bytes)
            if checkpoint_max_entry_bytes is None
            else min(int(checkpoint_max_entry_bytes), checkpoint_max_bytes)
        )
        if resolved_entry_cap < 1024:
            raise ValueError("checkpoint_max_entry_bytes must be >= 1024")
        self._lock = threading.RLock()
        self._ttl_seconds = float(checkpoint_ttl_seconds)
        self._max_bytes = int(checkpoint_max_bytes)
        self._max_entry_bytes = resolved_entry_cap
        self._clock = clock or time.monotonic
        self._on_checkpoint_removed = on_checkpoint_removed
        self._active: dict[str, AgentSessionState] = {}
        # Strict (session_id, run_id) -> client_id map for active runs.
        self._active_runs: dict[tuple[str, str], str] = {}
        self._checkpoints: OrderedDict[tuple[str, str], _CheckpointEntry] = OrderedDict()
        self._total_checkpoint_bytes = 0

    def set_on_checkpoint_removed(
        self, callback: CheckpointRemovedCallback | None
    ) -> None:
        """Register callback invoked whenever a checkpoint is ACKed, expired, or evicted."""
        with self._lock:
            self._on_checkpoint_removed = callback

    def _notify_removed(self, removed: list[tuple[str, str]]) -> None:
        if not removed:
            return
        with self._lock:
            callback = self._on_checkpoint_removed
        if callback is None:
            return
        for session_id, run_id in removed:
            try:
                callback(session_id, run_id)
            except Exception as exc:
                logger.warning(
                    "client_checkpoint.cleanup_callback_failed session_ref=%s run_ref=%s error_type=%s",
                    log_ref(session_id),
                    log_ref(run_id),
                    type(exc).__name__,
                )

    def _prune_expired_locked(self) -> list[tuple[str, str]]:
        now = self._clock()
        expired_keys = [
            key for key, entry in self._checkpoints.items() if entry.expires_at <= now
        ]
        removed: list[tuple[str, str]] = []
        for key in expired_keys:
            entry = self._checkpoints.pop(key, None)
            if entry is not None:
                self._total_checkpoint_bytes = max(
                    0, self._total_checkpoint_bytes - entry.size_bytes
                )
                removed.append(key)
        return removed

    def _evict_for_budget_locked(self, incoming_bytes: int) -> list[tuple[str, str]]:
        removed: list[tuple[str, str]] = []
        while (
            self._checkpoints
            and self._total_checkpoint_bytes + incoming_bytes > self._max_bytes
        ):
            key, evicted = self._checkpoints.popitem(last=False)
            self._total_checkpoint_bytes = max(
                0, self._total_checkpoint_bytes - evicted.size_bytes
            )
            removed.append(key)
        return removed

    def prune_expired(self) -> int:
        """Explicitly purge expired checkpoints and notify cleanup callbacks."""
        with self._lock:
            removed = self._prune_expired_locked()
        self._notify_removed(removed)
        return len(removed)

    # -- run lifecycle helpers ------------------------------------------------
    def seed_run(
        self,
        state: AgentSessionState,
        *,
        run_id: str | None = None,
    ) -> None:
        """Register the initial state (and optional run binding) of an accepted run."""
        with self._lock:
            self._active[state.session_id] = deepcopy(state)
            if run_id and state.client_id:
                self._active_runs[(state.session_id, run_id)] = state.client_id

    def bind_active_run(
        self,
        session_id: str,
        run_id: str,
        *,
        client_id: str,
    ) -> None:
        """Bind an accepted ``(session_id, run_id)`` pair to its verified owner."""
        if not client_id:
            return
        with self._lock:
            self._active_runs[(session_id, run_id)] = client_id

    def discard_active(
        self,
        session_id: str,
        *,
        run_id: str | None = None,
    ) -> None:
        """Drop an active run slot when scheduling fails before execution starts."""
        with self._lock:
            self._active.pop(session_id, None)
            if run_id is not None:
                self._active_runs.pop((session_id, run_id), None)
            else:
                stale = [key for key in self._active_runs if key[0] == session_id]
                for key in stale:
                    self._active_runs.pop(key, None)

    def finish_run(
        self,
        session_id: str,
        *,
        run_id: str,
        client_id: str,
        revision: int,
        detail: ChatSessionDetailDto,
        summary: ChatSessionSummaryDto,
    ) -> ClientSessionCheckpointDto | None:
        """Move a finished run's state from active memory into the TTL checkpoint cache."""
        removed: list[tuple[str, str]] = []
        result: ClientSessionCheckpointDto | None = None
        try:
            with self._lock:
                removed.extend(self._prune_expired_locked())
                state = self._active.pop(session_id, None)
                self._active_runs.pop((session_id, run_id), None)
                if state is None:
                    return None
                # Strip server-side client_id from the portable snapshot stored in IndexedDB.
                state_payload = state_to_dict(state)
                state_payload["client_id"] = None
                checkpoint = ClientSessionCheckpointDto(
                    session_id=session_id,
                    run_id=run_id,
                    revision=revision,
                    state=state_payload,
                    detail=detail,
                    summary=summary,
                )
                size_bytes = _estimate_checkpoint_bytes(checkpoint)
                if size_bytes > self._max_entry_bytes or size_bytes > self._max_bytes:
                    logger.warning(
                        "client_checkpoint.oversized_dropped session_ref=%s run_ref=%s "
                        "size_bytes=%s max_entry_bytes=%s max_bytes=%s",
                        log_ref(session_id),
                        log_ref(run_id),
                        size_bytes,
                        self._max_entry_bytes,
                        self._max_bytes,
                    )
                    removed.append((session_id, run_id))
                    return None
                key = (session_id, run_id)
                previous = self._checkpoints.pop(key, None)
                if previous is not None:
                    self._total_checkpoint_bytes = max(
                        0, self._total_checkpoint_bytes - previous.size_bytes
                    )
                removed.extend(self._evict_for_budget_locked(size_bytes))
                self._checkpoints[key] = _CheckpointEntry(
                    session_id=session_id,
                    run_id=run_id,
                    client_id=client_id,
                    checkpoint=checkpoint,
                    size_bytes=size_bytes,
                    expires_at=self._clock() + self._ttl_seconds,
                )
                self._total_checkpoint_bytes += size_bytes
                result = checkpoint
        finally:
            self._notify_removed(removed)
        return result

    def get_checkpoint(
        self,
        session_id: str,
        run_id: str,
        *,
        client_id: str,
    ) -> ClientSessionCheckpointDto | None:
        """Return a non-expired checkpoint owned by ``client_id``, or None."""
        if not client_id:
            return None
        removed: list[tuple[str, str]] = []
        try:
            with self._lock:
                removed = self._prune_expired_locked()
                entry = self._checkpoints.get((session_id, run_id))
                if entry is None or not client_can_access(entry.client_id, client_id):
                    return None
                self._checkpoints.move_to_end((session_id, run_id))
                return entry.checkpoint
        finally:
            self._notify_removed(removed)

    def ack_checkpoint(
        self,
        session_id: str,
        run_id: str,
        *,
        client_id: str,
    ) -> bool:
        """Delete an owned checkpoint after the browser confirms local persistence."""
        if not client_id:
            return False
        removed: list[tuple[str, str]] = []
        deleted = False
        try:
            with self._lock:
                removed.extend(self._prune_expired_locked())
                key = (session_id, run_id)
                entry = self._checkpoints.get(key)
                if entry is None or not client_can_access(entry.client_id, client_id):
                    return False
                self._checkpoints.pop(key, None)
                self._total_checkpoint_bytes = max(
                    0, self._total_checkpoint_bytes - entry.size_bytes
                )
                removed.append(key)
                deleted = True
        finally:
            self._notify_removed(removed)
        return deleted

    def verify_run_owner(
        self,
        session_id: str,
        run_id: str,
        *,
        client_id: str,
    ) -> bool:
        """Strictly verify ownership of one specific ``(session_id, run_id)`` pair."""
        if not client_id:
            return False
        removed: list[tuple[str, str]] = []
        try:
            with self._lock:
                removed = self._prune_expired_locked()
                active_owner = self._active_runs.get((session_id, run_id))
                if active_owner is not None:
                    return client_can_access(active_owner, client_id)
                entry = self._checkpoints.get((session_id, run_id))
                if entry is not None:
                    return client_can_access(entry.client_id, client_id)
                return False
        finally:
            self._notify_removed(removed)

    def verify_session_owner(self, session_id: str, *, client_id: str) -> bool:
        """Check ownership of the currently active run for ``session_id`` only.

        Never grants access via historical checkpoints of other runs; callers
        with a ``run_id`` must use :meth:`verify_run_owner`.
        """
        if not client_id:
            return False
        with self._lock:
            active = self._active.get(session_id)
            return active is not None and client_can_access(active.client_id, client_id)

    # -- SessionStateRepository / SessionStore protocol -----------------------
    def health(self) -> dict[str, Any]:
        removed: list[tuple[str, str]] = []
        try:
            with self._lock:
                removed = self._prune_expired_locked()
                return {
                    "backend": "client",
                    "persistent": True,
                    "ephemeral": False,
                    "active_runs": len(self._active),
                    "checkpoint_count": len(self._checkpoints),
                    "checkpoint_bytes": self._total_checkpoint_bytes,
                    "checkpoint_max_bytes": self._max_bytes,
                    "checkpoint_max_entry_bytes": self._max_entry_bytes,
                    "checkpoint_ttl_seconds": self._ttl_seconds,
                }
        finally:
            self._notify_removed(removed)

    def get_or_create_session(self, session_id: str) -> AgentSessionState:
        with self._lock:
            state = self._active.get(session_id)
            if state is None:
                state = AgentSessionState(session_id=session_id)
                self._active[session_id] = state
            return deepcopy(state)

    def get_session_unscoped(self, session_id: str) -> AgentSessionState | None:
        with self._lock:
            state = self._active.get(session_id)
            return deepcopy(state) if state is not None else None

    def get_session(
        self, session_id: str, *, client_id: str
    ) -> AgentSessionState | None:
        if not client_id:
            return None
        with self._lock:
            state = self._active.get(session_id)
            if state is None or not client_can_access(state.client_id, client_id):
                return None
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
        return []

    def delete_session(self, session_id: str, *, client_id: str) -> bool:
        return False

    def set_session_pinned(
        self, session_id: str, *, pinned: bool, client_id: str
    ) -> ChatSessionSummaryRecord | None:
        return None

    def save_session(self, state: AgentSessionState) -> None:
        with self._lock:
            self._active[state.session_id] = deepcopy(state)
