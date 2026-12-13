"""Unit tests for chat run preparation outside the event loop."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import pytest

from app.agent.runtime.session_state import AgentSessionState, SessionOwnershipError
from app.protocol.messages import ChatRequest
from app.services.chat.chat_run_service import ChatRunService


class _RecordingStore:
    """Session store that records calls and can simulate blocking remote I/O."""

    def __init__(
        self,
        *,
        delay: float = 0.0,
        entered: threading.Event | None = None,
        release: threading.Event | None = None,
    ) -> None:
        self.delay = delay
        self.entered = entered
        self.release = release
        self.states: dict[str, AgentSessionState] = {}
        self.reads: list[str] = []
        self.saves: list[str] = []
        self.active = 0
        self.max_active = 0

    def _wait(self) -> None:
        if self.entered is not None:
            self.entered.set()
        if self.release is not None:
            self.release.wait(timeout=2.0)
        elif self.delay:
            time.sleep(self.delay)

    def get_or_create_session(self, session_id: str) -> AgentSessionState:
        self.reads.append(session_id)
        self._wait()
        state = self.states.get(session_id)
        if state is None:
            state = AgentSessionState(session_id=session_id)
            self.states[session_id] = state
        return state

    def save_session(self, state: AgentSessionState) -> None:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            self.saves.append(state.session_id)
            self.states[state.session_id] = state
        finally:
            self.active -= 1


class _IdleRuns:
    """Run manager stub: not draining and no run active."""

    draining = False

    @staticmethod
    def is_active(session_id: str) -> bool:
        return False


def _service(store: _RecordingStore) -> ChatRunService:
    return ChatRunService(runtime=Any, runs=_IdleRuns(), session_store=store)  # type: ignore[arg-type]


def test_new_session_skips_read_and_saves_once() -> None:
    async def scenario() -> None:
        store = _RecordingStore()
        service = _service(store)

        prepared = await service._prepare(ChatRequest(message="最近的机厅"))

        assert prepared.session_id is not None and prepared.session_id.startswith("s_")
        assert store.reads == []
        assert store.saves == [prepared.session_id]
        assert store.states[prepared.session_id].status == "running"
        assert service._prepare_locks == {}

    asyncio.run(scenario())


def test_existing_session_is_read_before_it_is_marked_running() -> None:
    async def scenario() -> None:
        store = _RecordingStore()
        store.states["s_existing"] = AgentSessionState(session_id="s_existing", status="idle")
        service = _service(store)

        prepared = await service._prepare(ChatRequest(session_id="s_existing", message="继续"))

        assert prepared.session_id == "s_existing"
        assert store.reads == ["s_existing"]
        assert store.saves == ["s_existing"]
        assert store.states["s_existing"].status == "running"
        assert service._prepare_locks == {}

    asyncio.run(scenario())


def test_ownership_mismatch_does_not_save_or_leak_the_lock() -> None:
    async def scenario() -> None:
        store = _RecordingStore()
        store.states["s_owned"] = AgentSessionState(session_id="s_owned", client_id="alice")
        service = _service(store)

        with pytest.raises(SessionOwnershipError):
            await service._prepare(ChatRequest(session_id="s_owned", client_id="bob", message="继续"))

        assert store.saves == []
        assert service._prepare_locks == {}

    asyncio.run(scenario())


def test_same_session_preparations_are_serialized() -> None:
    async def scenario() -> None:
        store = _RecordingStore(delay=0.02)
        store.states["s_serial"] = AgentSessionState(session_id="s_serial")
        service = _service(store)

        await asyncio.gather(
            *(service._prepare(ChatRequest(session_id="s_serial", message=f"第{i}次")) for i in range(3))
        )

        assert store.max_active == 1
        assert store.saves == ["s_serial", "s_serial", "s_serial"]
        assert service._prepare_locks == {}

    asyncio.run(scenario())


def test_preparation_does_not_block_the_event_loop() -> None:
    async def scenario() -> None:
        entered = threading.Event()
        release = threading.Event()
        store = _RecordingStore(entered=entered, release=release)
        store.states["s_slow"] = AgentSessionState(session_id="s_slow")
        service = _service(store)

        started = time.monotonic()
        prepare_task = asyncio.create_task(service._prepare(ChatRequest(session_id="s_slow", message="继续")))
        while not entered.is_set():
            await asyncio.sleep(0.01)
        release.set()
        await asyncio.wait_for(prepare_task, timeout=5.0)

        # A synchronous store call would hold the loop for the 2s release wait
        # before this coroutine could observe `entered`.
        assert time.monotonic() - started < 1.5

    asyncio.run(scenario())
