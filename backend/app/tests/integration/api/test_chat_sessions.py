from __future__ import annotations

import asyncio
from pathlib import Path

from app.agent.llm.provider_adapter import ModelResponse
from app.agent.runtime.session_state import AgentSessionState, AgentTurn
from backend.app.tests.integration.support._api_test_support import (
    InMemorySessionStateRepository,
    _authenticate_client,
    _build_client,
    _slow_provider,
    _stub_provider_adapter,
    _wait_for_session_status,
)


def test_chat_session_detail_supports_legacy_route_payload(tmp_path: Path) -> None:
    legacy_shop = {"source": "bemanicn", "id": 10, "name": "Gamma Arcade", "arcade_count": 1}
    legacy_route = {
        "provider": "amap",
        "mode": "walking",
        "distance_m": 1200,
        "duration_s": 900,
        "polyline": [
            {"lng": 116.397428, "lat": 39.90923},
            {"lng": 116.407428, "lat": 39.91923},
        ],
    }
    fake_store = InMemorySessionStateRepository()
    fake_store.seed(
        AgentSessionState(
            session_id="legacy-session",
            client_id="legacy-owner",
            turn_index=1,
            intent="navigate",
            status="completed",
            turns=[
                AgentTurn(role="user", content="how to go"),
                AgentTurn(
                    role="assistant",
                    content="route ready",
                    payload={
                        "final": True,
                        "map_artifacts": {
                            "shops": [legacy_shop],
                            "route": legacy_route,
                            "destination": legacy_shop,
                            "view_payload": {"version": 1, "scene": "agent_route"},
                        },
                    },
                ),
            ],
            working_memory={"artifacts": {"shops": [legacy_shop], "route": legacy_route}, "reply": "route ready"},
        )
    )
    client = _build_client(tmp_path, session_store=fake_store)
    _authenticate_client(client, "legacy-owner")

    resp = client.get("/api/chat/sessions/legacy-session")

    assert resp.status_code == 200
    body = resp.json()
    assert body["route"]["origin"]["lng"] == 116.397428
    assert body["destination"]["id"] == 10
    assert body["turns"][-1]["map_artifacts"]["route"]["distance_m"] == 1200
    assert body["turns"][-1]["map_artifacts"]["destination"]["id"] == 10
    assert "client_location" in body
    assert "view_payload" in body

def test_session_list_exposes_artifact_shop_search_index(tmp_path: Path) -> None:
    store = InMemorySessionStateRepository()
    store.seed(
        AgentSessionState(
            session_id="s_artifacts",
            client_id="artifact-owner",
            status="completed",
            turns=[
                AgentTurn(role="user", content="星极怎么走"),
                AgentTurn(
                    role="assistant",
                    content="路线已经准备好了",
                    payload={
                        "map_artifacts": {
                            "shops": [
                                {"name": "星极游戏中心", "name_pinyin": "xing-ji-you-xi-zhong-xin"}
                            ]
                        }
                    },
                ),
            ],
        )
    )
    client = _build_client(tmp_path, session_store=store)
    _authenticate_client(client, "artifact-owner")

    response = client.get("/api/chat/sessions")

    assert response.status_code == 200
    [summary] = response.json()
    assert summary["artifact_shops"] == [
        {"name": "星极游戏中心", "name_pinyin": "xing-ji-you-xi-zhong-xin"}
    ]


def test_chat_reuses_session_context(tmp_path: Path, chat_clock) -> None:
    client = _build_client(tmp_path, chat_clock=chat_clock)
    _authenticate_client(client, "test-client")
    _stub_provider_adapter(client)

    first_resp = client.post("/api/chat", json={"client_id": "test-client", "message": "find Gamma", "page_size": 3})
    assert first_resp.status_code == 200
    first_payload = first_resp.json()
    session_id = first_payload["session_id"]

    chat_clock.advance()  # Pass the submission cooldown without sleeping.
    second_resp = client.post(
        "/api/chat",
        json={"client_id": "test-client", "session_id": session_id, "message": "continue with previous result"},
    )
    assert second_resp.status_code == 200
    second_payload = second_resp.json()
    assert second_payload["session_id"] == session_id

    sessions_resp = client.get("/api/chat/sessions")
    assert sessions_resp.status_code == 200
    sessions = sessions_resp.json()
    assert sessions
    assert sessions[0]["session_id"] == session_id
    assert sessions[0]["turn_count"] == 4

    detail_resp = client.get(f"/api/chat/sessions/{session_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["session_id"] == session_id
    assert detail["status"] == "completed"
    assert detail["turn_count"] == 4
    turns = detail["turns"]
    assert turns
    assert turns[0]["role"] == "user"
    assert turns[-1]["role"] == "assistant"

    delete_resp = client.delete(f"/api/chat/sessions/{session_id}")
    assert delete_resp.status_code == 204

    deleted_detail = client.get(f"/api/chat/sessions/{session_id}")
    assert deleted_detail.status_code == 404


def test_chat_session_persists_thinking_effort_and_renders_updates(tmp_path: Path, chat_clock) -> None:
    client = _build_client(tmp_path, chat_clock=chat_clock)
    _authenticate_client(client, "test-client")
    efforts: list[str | None] = []

    async def fake_complete(**kwargs):
        efforts.append(kwargs.get("reasoning_effort"))
        return ModelResponse(text="好的。", status="completed")

    client.app.state.container.react_runtime._provider_adapter.complete = fake_complete  # type: ignore[method-assign]

    # Without an explicit choice the chat defaults to medium thinking.
    first = client.post("/api/chat", json={"client_id": "test-client", "message": "你好"})
    assert first.status_code == 200
    session_id = first.json()["session_id"]
    detail = client.get(f"/api/chat/sessions/{session_id}").json()
    assert detail["reasoning_effort"] == "medium"
    state = client.app.state.container.session_store.get_session(session_id, client_id="test-client")
    assert state is not None
    assert state.working_memory["reasoning_effort"] == "medium"
    assert any(
        'runtime_state.reasoning_effort has updated:"medium"' in line
        for turn in state.turns
        if turn.role == "user"
        for line in turn.payload.get("context_updates", [])
    )

    # Turning thinking off stores the choice and tells the model on that turn.
    chat_clock.advance()
    second = client.post(
        "/api/chat",
        json={
            "client_id": "test-client",
            "session_id": session_id,
            "message": "继续",
            "reasoning_effort": "none",
        },
    )
    assert second.status_code == 200
    detail = client.get(f"/api/chat/sessions/{session_id}").json()
    assert detail["reasoning_effort"] == "none"
    state = client.app.state.container.session_store.get_session(session_id, client_id="test-client")
    assert state is not None
    assert state.working_memory["reasoning_effort"] == "none"
    latest_user_turn = [turn for turn in state.turns if turn.role == "user"][-1]
    assert latest_user_turn.payload["context_updates"] == [
        'runtime_state.reasoning_effort has updated:"none"'
    ]
    assert efforts == ["medium", "none"]

    # A later client that omits the field keeps the stored selection.
    chat_clock.advance()
    third = client.post(
        "/api/chat",
        json={"client_id": "test-client", "session_id": session_id, "message": "继续"},
    )
    assert third.status_code == 200
    assert client.get(f"/api/chat/sessions/{session_id}").json()["reasoning_effort"] == "none"
    assert efforts == ["medium", "none", "none"]


def test_chat_rejects_unknown_thinking_effort(tmp_path: Path) -> None:
    client = _build_client(tmp_path)
    _authenticate_client(client, "test-client")

    response = client.post(
        "/api/chat",
        json={"message": "你好", "reasoning_effort": "high"},
    )

    assert response.status_code == 422


def test_chat_sessions_are_scoped_by_client_id(tmp_path: Path, chat_clock) -> None:
    client = _build_client(tmp_path, chat_clock=chat_clock)

    _authenticate_client(client, "client-a")
    first_resp = client.post(
        "/api/chat",
        json={"message": "find Gamma", "page_size": 3},
    )
    assert first_resp.status_code == 200
    first_session_id = first_resp.json()["session_id"]

    chat_clock.advance()  # Pass the submission cooldown without sleeping.
    _authenticate_client(client, "client-b")
    second_resp = client.post(
        "/api/chat",
        json={"message": "find Gamma", "page_size": 3},
    )
    assert second_resp.status_code == 200
    second_session_id = second_resp.json()["session_id"]

    _authenticate_client(client, "client-a")
    first_list_resp = client.get("/api/chat/sessions")
    assert first_list_resp.status_code == 200
    assert [row["session_id"] for row in first_list_resp.json()] == [first_session_id]

    _authenticate_client(client, "client-b")
    second_list_resp = client.get("/api/chat/sessions")
    assert second_list_resp.status_code == 200
    assert [row["session_id"] for row in second_list_resp.json()] == [second_session_id]

    wrong_detail_resp = client.get(f"/api/chat/sessions/{first_session_id}")
    assert wrong_detail_resp.status_code == 404

    chat_clock.advance()  # Pass the submission cooldown without sleeping.
    wrong_continue_resp = client.post(
        "/api/chat",
        json={
            "client_id": "client-a",  # Untrusted body field must not override cookie owner.
            "session_id": first_session_id,
            "message": "continue from another client",
        },
    )
    assert wrong_continue_resp.status_code == 404

    wrong_delete_resp = client.delete(f"/api/chat/sessions/{first_session_id}")
    assert wrong_delete_resp.status_code == 404

    _authenticate_client(client, "client-a")
    right_delete_resp = client.delete(f"/api/chat/sessions/{first_session_id}")
    assert right_delete_resp.status_code == 204

def test_chat_dispatch_rejects_duplicate_running_session(tmp_path: Path, chat_clock) -> None:
    client = _build_client(tmp_path, chat_clock=chat_clock)
    _authenticate_client(client, "test-client")
    _stub_provider_adapter(client)
    runtime = client.app.state.container.react_runtime
    original_run_chat = runtime.run_chat

    async def slow_run_chat(request, *, events):
        await asyncio.sleep(0.2)
        return await original_run_chat(request, events=events)

    runtime.run_chat = slow_run_chat  # type: ignore[method-assign]

    session_id = "s_duplicate123"
    first_resp = client.post(
        "/api/chat/sessions",
        json={"client_id": "test-client", "session_id": session_id, "message": "find Gamma", "page_size": 3},
    )
    assert first_resp.status_code == 202

    chat_clock.advance()  # Pass the submission cooldown without sleeping.
    second_resp = client.post(
        "/api/chat/sessions",
        json={"client_id": "test-client", "session_id": session_id, "message": "find Gamma again", "page_size": 3},
    )
    assert second_resp.status_code == 409

    _wait_for_session_status(client, session_id, "completed")

def test_cancel_running_chat_preserves_context_for_the_next_input(tmp_path: Path, chat_clock) -> None:
    client = _build_client(tmp_path, chat_clock=chat_clock)
    _authenticate_client(client, "test-client")
    _slow_provider(client)
    session_id = "s_cancelled123"
    first = client.post(
        "/api/chat/sessions",
        json={"client_id": "test-client", "session_id": session_id, "message": "find Gamma", "page_size": 3},
    )
    assert first.status_code == 202

    cancelled = client.post(f"/api/chat/sessions/{session_id}/runs/{first.json()['run_id']}/cancel")
    assert cancelled.status_code == 200
    cancelled_detail = cancelled.json()
    assert cancelled_detail["status"] == "failed"
    assert "上下文" in cancelled_detail["last_error"]
    assert [turn["content"] for turn in cancelled_detail["turns"]] == ["find Gamma"]

    _stub_provider_adapter(client, reply="continued from saved context")
    chat_clock.advance()  # Pass the submission cooldown without sleeping.
    second = client.post(
        "/api/chat/sessions",
        json={"client_id": "test-client", "session_id": session_id, "message": "continue", "page_size": 3},
    )
    assert second.status_code == 202
    completed = _wait_for_session_status(client, session_id, "completed")
    assert [turn["content"] for turn in completed["turns"]] == [
        "find Gamma",
        "continue",
        "continued from saved context",
    ]


def test_chat_session_pin_round_trip(tmp_path: Path, chat_clock) -> None:
    client = _build_client(tmp_path, chat_clock=chat_clock)
    _authenticate_client(client, "client-a")
    _stub_provider_adapter(client)

    first = client.post("/api/chat", json={"message": "find Gamma", "page_size": 3})
    assert first.status_code == 200
    first_id = first.json()["session_id"]
    chat_clock.advance()  # Pass the submission cooldown without sleeping.
    second = client.post("/api/chat", json={"message": "find another", "page_size": 3})
    assert second.status_code == 200
    second_id = second.json()["session_id"]

    before = client.get("/api/chat/sessions").json()
    before_order = [row["session_id"] for row in before]
    assert set(before_order) == {first_id, second_id}
    assert all(row["pinned_at"] is None for row in before)

    pinned = client.put(f"/api/chat/sessions/{first_id}/pin", json={"pinned": True})
    assert pinned.status_code == 200
    pinned_payload = pinned.json()
    assert pinned_payload["session_id"] == first_id
    assert pinned_payload["pinned_at"]
    before_first = next(row for row in before if row["session_id"] == first_id)
    # A pin is UI state: it must not bump updated_at or reorder the API list.
    assert pinned_payload["updated_at"] == before_first["updated_at"]

    after = client.get("/api/chat/sessions").json()
    assert [row["session_id"] for row in after] == before_order
    pins = {row["session_id"]: row["pinned_at"] for row in after}
    assert pins[first_id] == pinned_payload["pinned_at"]
    assert pins[second_id] is None

    _authenticate_client(client, "client-b")
    foreign = client.put(f"/api/chat/sessions/{first_id}/pin", json={"pinned": False})
    assert foreign.status_code == 404
    _authenticate_client(client, "client-a")
    missing = client.put("/api/chat/sessions/s_missing/pin", json={"pinned": True})
    assert missing.status_code == 404

    unpinned = client.put(f"/api/chat/sessions/{first_id}/pin", json={"pinned": False})
    assert unpinned.status_code == 200
    assert unpinned.json()["pinned_at"] is None
    assert all(row["pinned_at"] is None for row in client.get("/api/chat/sessions").json())
