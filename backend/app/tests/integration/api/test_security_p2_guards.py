"""Regression tests for P2 security guards: coords, rate limits, SSE limits, atomic delete, chunked uploads."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.agent.runtime.session_state import AgentSessionState, AgentTurn
from app.services.security.rate_limit import SlidingWindowRateLimiter, SSEConnectionGuard
from backend.app.tests.integration.support._api_test_support import (
    InMemorySessionStateRepository,
    _authenticate_client,
    _build_client,
    _slow_provider,
    _stub_provider_adapter,
)


def test_reverse_geocode_rejects_infinity_nan_and_out_of_range(tmp_path: Path) -> None:
    client = _build_client(tmp_path)

    for raw_body in (
        '{"lng": Infinity, "lat": 0}',
        '{"lng": NaN, "lat": 0}',
        '{"lng": 181, "lat": 0}',
        '{"lng": 0, "lat": -91}',
        '{"lng": 121.4, "lat": 31.2, "accuracy_m": Infinity}',
    ):
        resp = client.post(
            "/api/location/reverse-geocode",
            content=raw_body,
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422, f"Expected 422 for {raw_body}, got {resp.status_code}"


def test_reverse_geocode_and_arcade_list_rate_limits(tmp_path: Path) -> None:
    client = _build_client(tmp_path)
    container = client.app.state.container
    container.reverse_geocode_rate_limiter = SlidingWindowRateLimiter(limit=2, window_seconds=60.0)
    container.arcade_list_rate_limiter = SlidingWindowRateLimiter(limit=2, window_seconds=60.0)

    for _ in range(2):
        assert client.post("/api/location/reverse-geocode", json={"lng": 121.4, "lat": 31.2}).status_code == 200
    limited_geo = client.post("/api/location/reverse-geocode", json={"lng": 121.4, "lat": 31.2})
    assert limited_geo.status_code == 429
    assert int(limited_geo.headers["Retry-After"]) >= 1

    for _ in range(2):
        assert client.get("/api/arcades").status_code == 200
    limited_list = client.get("/api/arcades")
    assert limited_list.status_code == 429
    assert int(limited_list.headers["Retry-After"]) >= 1


def test_query_and_identifier_length_constraints(tmp_path: Path) -> None:
    client = _build_client(tmp_path)
    assert client.get("/api/arcades", params={"keyword": "x" * 129}).status_code == 422
    assert client.get("/api/chat/sessions/bad..session!id").status_code == 422
    assert client.post("/api/chat", json={"session_id": "bad,id\"inject", "message": "hi"}).status_code == 422


def test_sse_connection_guard_and_replay_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SSE_MAX_REPLAY_EVENTS", "2")
    client = _build_client(tmp_path)
    _stub_provider_adapter(client, reply="测试回复")
    resp = client.post("/api/chat", json={"message": "find Gamma"})
    assert resp.status_code == 200
    session_id = resp.json()["session_id"]
    run_id = resp.json()["run_id"]

    # Replay cap triggers stream.reset when backlog exceeds max_replay_events.
    stream_resp = client.get(f"/api/stream/{session_id}", params={"run_id": run_id, "last_event_id": 0})
    assert stream_resp.status_code == 200
    assert "stream.reset" in stream_resp.text

    # Guard limits concurrent streams and releases slots on exit.
    guard = SSEConnectionGuard(max_per_client=1, max_per_ip=1)
    client.app.state.container.sse_guard = guard
    guard.acquire(client_id="test-client", source_ip="testclient")
    try:
        rejected = client.get(f"/api/stream/{session_id}", params={"run_id": run_id})
        assert rejected.status_code == 429
    finally:
        guard.release(client_id="test-client", source_ip="testclient")

    allowed = client.get(f"/api/stream/{session_id}", params={"run_id": run_id})
    assert allowed.status_code == 200


def test_speech_chunked_oversized_upload_rejected_before_parsing(tmp_path: Path) -> None:
    client = _build_client(tmp_path)
    container = client.app.state.container
    container.settings = replace(container.settings, asr_max_audio_bytes=1024)
    container.speech_asr = MagicMock(enabled=True)

    # Stream body in chunks without a Content-Length header to exercise chunked transfer enforcement.
    def chunk_generator():
        yield b"--boundary\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.wav\"\r\nContent-Type: audio/wav\r\n\r\n"
        for _ in range(30):
            yield b"0" * 1024
        yield b"\r\n--boundary--\r\n"

    resp = client.post(
        "/api/speech/transcriptions",
        content=chunk_generator(),
        headers={"Content-Type": "multipart/form-data; boundary=boundary"},
    )
    assert resp.status_code == 413


def test_global_body_size_limit_rejects_oversized_json_and_chunked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "2048")
    client = _build_client(tmp_path)

    resp = client.post(
        "/api/location/reverse-geocode",
        content=(" " * 3000).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 413

    def chunked():
        for _ in range(4):
            yield b" " * 1024

    resp_chunked = client.post(
        "/api/location/reverse-geocode",
        content=chunked(),
        headers={"Content-Type": "application/json"},
    )
    assert resp_chunked.status_code == 413


def test_atomic_delete_and_dispatch_do_not_interleave(tmp_path: Path, chat_clock) -> None:
    store = InMemorySessionStateRepository()
    store.seed(
        AgentSessionState(
            session_id="s_race001",
            client_id="test-client",
            status="completed",
            turns=[AgentTurn(role="user", content="hello")],
        )
    )
    client = _build_client(tmp_path, session_store=store, chat_clock=chat_clock)
    _slow_provider(client, delay_seconds=0.3)

    # Dispatch acquires _session_lock first; concurrent delete must serialize
    # behind it, observe the active run, and fail deterministically with 409
    # while leaving the running session intact.
    async def race_dispatch_first() -> tuple[int, int]:
        chat_runs = client.app.state.container.chat_runs
        from app.protocol.messages import ChatRequest
        from app.session.models import SessionBusyError

        req = ChatRequest(session_id="s_race001", client_id="test-client", message="go")

        async def do_dispatch() -> int:
            await chat_runs.dispatch(req)
            return 202

        async def do_delete() -> int:
            try:
                deleted = await chat_runs.delete_session("s_race001", client_id="test-client")
                return 204 if deleted else 404
            except SessionBusyError:
                return 409

        return await asyncio.gather(do_dispatch(), do_delete())

    dispatch_code, delete_code = client.portal.call(race_dispatch_first)  # type: ignore[union-attr]
    assert dispatch_code == 202
    assert delete_code == 409
    assert client.app.state.container.run_manager.is_active("s_race001") is True
    assert store.get_session("s_race001", client_id="test-client") is not None

    # Cancel and delete cleanly; verify run_manager and store are both cleared.
    run = client.app.state.container.run_manager.current("s_race001")
    assert run is not None
    assert client.post(f"/api/chat/sessions/s_race001/runs/{run.run_id}/cancel").status_code == 200
    assert client.delete("/api/chat/sessions/s_race001").status_code == 204
    assert client.app.state.container.run_manager.current("s_race001") is None
    assert store.get_session_unscoped("s_race001") is None


def test_atomic_delete_and_run_completion_do_not_resurrect_session(
    tmp_path: Path, chat_clock
) -> None:
    store = InMemorySessionStateRepository()
    store.seed(
        AgentSessionState(
            session_id="s_finish_race",
            client_id="test-client",
            status="completed",
            turns=[AgentTurn(role="user", content="initial")],
        )
    )
    client = _build_client(tmp_path, session_store=store, chat_clock=chat_clock)
    _slow_provider(client, delay_seconds=0.15)

    # Start a run, then concurrently cancel (triggering _on_terminal persistence)
    # and attempt to delete. Verify no 500 occurs, and once delete succeeds the
    # terminal hook never resurrects the deleted session.
    async def race_cancel_and_delete() -> tuple[str, int]:
        chat_runs = client.app.state.container.chat_runs
        from app.protocol.messages import ChatRequest
        from app.session.models import SessionBusyError

        req = ChatRequest(session_id="s_finish_race", client_id="test-client", message="go")
        _, record = await chat_runs.dispatch(req)

        async def do_cancel() -> str:
            done = await chat_runs.cancel("s_finish_race", run_id=record.run_id, reason="stop")
            return done.status

        async def do_delete() -> int:
            try:
                deleted = await chat_runs.delete_session("s_finish_race", client_id="test-client")
                return 204 if deleted else 404
            except SessionBusyError:
                return 409

        return await asyncio.gather(do_cancel(), do_delete())

    final_status, delete_code = client.portal.call(race_cancel_and_delete)  # type: ignore[union-attr]
    assert final_status == "cancelled"
    assert delete_code in {204, 409}
    if delete_code == 409:
        # Run was still active during the concurrent delete; a follow-up delete must now succeed.
        assert client.delete("/api/chat/sessions/s_finish_race").status_code == 204
    # Either way, after deletion completes the session must not exist in store or run_manager.
    assert store.get_session_unscoped("s_finish_race") is None
    assert client.app.state.container.run_manager.current("s_finish_race") is None


def test_inline_run_and_concurrent_delete_serialize_on_session_lock(
    tmp_path: Path, chat_clock
) -> None:
    store = InMemorySessionStateRepository()
    store.seed(
        AgentSessionState(
            session_id="s_inline_race",
            client_id="test-client",
            status="completed",
            turns=[AgentTurn(role="user", content="initial")],
        )
    )
    client = _build_client(tmp_path, session_store=store, chat_clock=chat_clock)
    _slow_provider(client, delay_seconds=0.1)

    async def race_inline() -> tuple[str, int]:
        chat_runs = client.app.state.container.chat_runs
        from app.protocol.messages import ChatRequest
        from app.session.models import SessionBusyError

        req = ChatRequest(session_id="s_inline_race", client_id="test-client", message="inline")

        async def do_run() -> str:
            _resp, record = await chat_runs.run(req)
            return record.status

        async def do_delete() -> int:
            try:
                deleted = await chat_runs.delete_session("s_inline_race", client_id="test-client")
                return 204 if deleted else 404
            except SessionBusyError:
                return 409

        return await asyncio.gather(do_run(), do_delete())

    run_status, delete_code = client.portal.call(race_inline)  # type: ignore[union-attr]
    assert run_status == "completed"
    assert delete_code == 409
    assert store.get_session("s_inline_race", client_id="test-client") is not None
