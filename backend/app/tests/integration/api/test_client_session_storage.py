"""Integration tests for Phase 2 client-side session storage (SESSION_STORAGE=client)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from app.agent.llm.provider_adapter import ModelResponse
from app.infra.db.local.run_scoped_session_store import RunScopedSessionStore
from backend.app.tests.integration.support._api_test_support import (
    _authenticate_client,
    _build_client,
    _slow_provider,
    _stream_events,
    _stub_provider_adapter,
)


def _wait_for_checkpoint(
    client,
    session_id: str,
    run_id: str,
    *,
    timeout_seconds: float = 3.0,
) -> dict:
    deadline = time.monotonic() + timeout_seconds
    last_status = None
    while time.monotonic() < deadline:
        resp = client.get(f"/api/chat/sessions/{session_id}/runs/{run_id}/checkpoint")
        last_status = resp.status_code
        if resp.status_code == 200:
            return resp.json()
        time.sleep(0.03)
    raise AssertionError(
        f"checkpoint for {session_id}/{run_id} did not become ready (last status={last_status})"
    )


def test_client_mode_capabilities_health_and_404_endpoints(tmp_path: Path) -> None:
    store = RunScopedSessionStore()
    client = _build_client(tmp_path, session_store=store)

    cap = client.get("/api/capabilities")
    assert cap.status_code == 200
    assert cap.json() == {
        "session_storage": "client",
        "llm_configured": False,
        "amap_configured": True,
        "legacy_import_available": False,
    }

    internal = client.get("/internal/health")
    assert internal.status_code == 200
    session_health = internal.json()["session_store"]
    assert session_health["backend"] == "client"
    assert session_health["checkpoint_count"] == 0
    assert session_health["active_runs"] == 0

    for method, url, kwargs in (
        ("GET", "/api/chat/sessions", {}),
        ("GET", "/api/chat/sessions/s_any", {}),
        ("PUT", "/api/chat/sessions/s_any/pin", {"json": {"pinned": True}}),
        ("DELETE", "/api/chat/sessions/s_any", {}),
        ("GET", "/api/chat/sessions/s_any/export", {"params": {"format": "markdown"}}),
    ):
        resp = client.request(method, url, **kwargs)
        assert resp.status_code == 404, (method, url, resp.status_code)
        assert resp.json()["code"] == "session_storage_client"


def test_client_mode_multiturn_snapshot_checkpoint_and_ack(tmp_path: Path) -> None:
    store = RunScopedSessionStore()
    clock_now = 100.0
    client = _build_client(tmp_path, session_store=store, chat_clock=lambda: clock_now)

    seen_prompts: list[list[dict]] = []
    adapter = client.app.state.container.react_runtime._provider_adapter

    async def recording_complete(*, instructions, messages, tools, runtime_hints=None, **kwargs):
        seen_prompts.append(list(messages))
        turn_no = len(seen_prompts)
        return ModelResponse(
            text=f"reply #{turn_no}",
            status="completed",
            protocol="responses",
            reported_model="stub-model",
        )

    adapter.complete = recording_complete  # type: ignore[method-assign]

    # Turn 1: fresh session without snapshot.
    disp1 = client.post(
        "/api/chat/sessions",
        json={"session_id": "s_client_mt", "message": "第一轮：帮我找上海机厅"},
    )
    assert disp1.status_code == 202
    run1 = disp1.json()["run_id"]

    cp1 = _wait_for_checkpoint(client, "s_client_mt", run1)
    assert cp1["revision"] == 1
    assert cp1["detail"]["status"] == "completed"
    assert cp1["summary"]["title"] == "第一轮：帮我找上海机厅"
    assert cp1["state"]["client_id"] is None

    # SSE stream emitted session.checkpoint_ready before terminal run.state.
    events1 = _stream_events(client, "s_client_mt", run_id=run1)
    event_names = [e["event"] for e in events1]
    assert "session.checkpoint_ready" in event_names
    assert event_names.index("session.checkpoint_ready") < event_names.index("run.state", event_names.index("session.checkpoint_ready"))

    # Foreign client cannot read or ack the checkpoint.
    _authenticate_client(client, "foreign-client")
    assert (
        client.get(f"/api/chat/sessions/s_client_mt/runs/{run1}/checkpoint").status_code == 404
    )
    assert (
        client.delete(f"/api/chat/sessions/s_client_mt/runs/{run1}/checkpoint").status_code == 404
    )
    assert (
        client.get("/api/stream/s_client_mt", params={"run_id": run1}).status_code == 404
    )

    # Owner acknowledges checkpoint -> deleted from backend AND RunLog purged (P0-1).
    _authenticate_client(client, "test-client")
    run_log = client.app.state.container.run_log
    assert run_log.has_run("s_client_mt", run1) is True
    ack1 = client.delete(f"/api/chat/sessions/s_client_mt/runs/{run1}/checkpoint")
    assert ack1.status_code == 204
    assert (
        client.get(f"/api/chat/sessions/s_client_mt/runs/{run1}/checkpoint").status_code == 404
    )
    assert run_log.has_run("s_client_mt", run1) is False
    assert (
        client.get("/api/stream/s_client_mt", params={"run_id": run1}).status_code == 404
    )
    assert "reply #1" not in repr(run_log._books)

    # Turn 2: submit snapshot from turn 1 (even with spoofed client_id); verify
    # model sees Turn 1 context and snapshot never leaks into ChatRequest hints.
    clock_now += 31.0
    spoofed_snapshot = {**cp1["state"], "client_id": "spoofed-other"}
    disp2 = client.post(
        "/api/chat/sessions",
        json={
            "session_id": "s_client_mt",
            "message": "第二轮：哪家离地铁近？",
            "session_snapshot": spoofed_snapshot,
            "base_revision": cp1["revision"],
        },
    )
    assert disp2.status_code == 202
    run2 = disp2.json()["run_id"]
    cp2 = _wait_for_checkpoint(client, "s_client_mt", run2)
    assert cp2["revision"] == 2
    assert len(cp2["detail"]["turns"]) == 4
    assert [t["content"] for t in cp2["detail"]["turns"]] == [
        "第一轮：帮我找上海机厅",
        "reply #1",
        "第二轮：哪家离地铁近？",
        "reply #2",
    ]
    # Second LLM call received prior turns from the submitted snapshot.
    turn2_joined = "\n".join(str(m.get("content", "")) for m in seen_prompts[1])
    assert "第一轮：帮我找上海机厅" in turn2_joined
    assert "reply #1" in turn2_joined
    assert "session_snapshot" not in turn2_joined


def test_client_mode_active_409_cancel_and_failure_checkpoints(tmp_path: Path) -> None:
    store = RunScopedSessionStore()
    clock_now = 200.0
    client = _build_client(tmp_path, session_store=store, chat_clock=lambda: clock_now)
    _slow_provider(client, delay_seconds=5.0)

    disp = client.post(
        "/api/chat/sessions",
        json={"session_id": "s_cancel_c", "message": "慢查询"},
    )
    assert disp.status_code == 202
    run_id = disp.json()["run_id"]

    # While running, owner sees 409 run_still_active; foreign client sees 404.
    active_resp = client.get(f"/api/chat/sessions/s_cancel_c/runs/{run_id}/checkpoint")
    assert active_resp.status_code == 409
    assert active_resp.json()["code"] == "run_still_active"

    _authenticate_client(client, "foreign-client")
    assert (
        client.get(f"/api/chat/sessions/s_cancel_c/runs/{run_id}/checkpoint").status_code == 404
    )
    assert (
        client.post(f"/api/chat/sessions/s_cancel_c/runs/{run_id}/cancel").status_code == 404
    )

    # Owner cancels -> cancelled checkpoint is produced and returned.
    _authenticate_client(client, "test-client")
    cancel_resp = client.post(f"/api/chat/sessions/s_cancel_c/runs/{run_id}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "failed"

    cp = _wait_for_checkpoint(client, "s_cancel_c", run_id)
    assert cp["revision"] == 1
    assert cp["detail"]["status"] == "failed"
    assert cp["detail"]["current_run"]["status"] == "cancelled"

    # Failure run also creates a checkpoint.
    clock_now += 31.0
    adapter = client.app.state.container.react_runtime._provider_adapter

    async def failing_complete(**kwargs):
        raise RuntimeError("boom")

    adapter.complete = failing_complete  # type: ignore[method-assign]

    disp_fail = client.post(
        "/api/chat/sessions",
        json={"session_id": "s_fail_c", "message": "触发异常"},
    )
    assert disp_fail.status_code == 202
    fail_run = disp_fail.json()["run_id"]
    cp_fail = _wait_for_checkpoint(client, "s_fail_c", fail_run)
    assert cp_fail["detail"]["status"] == "failed"
    assert cp_fail["detail"]["last_error"]


def test_client_mode_snapshot_validation_and_ttl_expiry(
    tmp_path: Path, monkeypatch
) -> None:
    now = 500.0
    store = RunScopedSessionStore(checkpoint_ttl_seconds=10.0, clock=lambda: now)
    monkeypatch.setenv("CLIENT_SNAPSHOT_MAX_BYTES", "2048")
    monkeypatch.setenv("CLIENT_SNAPSHOT_MAX_TURNS", "2")
    client = _build_client(tmp_path, session_store=store)
    _stub_provider_adapter(client, reply="ok")

    base_snapshot = {
        "session_id": "s_valid1",
        "turns": [
            {"role": "user", "content": "a", "created_at": "2026-12-25T00:00:00Z"},
            {"role": "assistant", "content": "b", "created_at": "2026-12-25T00:00:01Z"},
        ],
        "working_memory": {},
        "created_at": "2026-12-25T00:00:00Z",
        "updated_at": "2026-12-25T00:00:01Z",
    }

    # Session id mismatch -> 422.
    assert (
        client.post(
            "/api/chat/sessions",
            json={
                "session_id": "s_other",
                "message": "hi",
                "session_snapshot": base_snapshot,
            },
        ).status_code
        == 422
    )

    # Too many turns -> 422.
    too_many_turns = {
        **base_snapshot,
        "turns": base_snapshot["turns"]
        + [{"role": "user", "content": "c", "created_at": "2026-12-25T00:00:02Z"}],
    }
    assert (
        client.post(
            "/api/chat/sessions",
            json={
                "session_id": "s_valid1",
                "message": "hi",
                "session_snapshot": too_many_turns,
            },
        ).status_code
        == 422
    )

    # Oversized snapshot -> 413.
    oversized = {
        **base_snapshot,
        "turns": [
            {"role": "user", "content": "x" * 3000, "created_at": "2026-12-25T00:00:00Z"}
        ],
    }
    assert (
        client.post(
            "/api/chat/sessions",
            json={
                "session_id": "s_valid1",
                "message": "hi",
                "session_snapshot": oversized,
            },
        ).status_code
        == 413
    )

    # Valid run expires after TTL.
    disp = client.post(
        "/api/chat/sessions",
        json={"session_id": "s_ttl1", "message": "hi"},
    )
    assert disp.status_code == 202
    run_id = disp.json()["run_id"]
    _wait_for_checkpoint(client, "s_ttl1", run_id)

    now += 15.0
    assert (
        client.get(f"/api/chat/sessions/s_ttl1/runs/{run_id}/checkpoint").status_code == 404
    )
    # Expired checkpoint also purged its RunLog replay book (P0-1).
    assert client.app.state.container.run_log.has_run("s_ttl1", run_id) is False


def test_client_mode_cross_client_same_session_id_run_isolation_and_ack_preserves_new_run(
    tmp_path: Path,
) -> None:
    """P0-2 & P0-1: Same session_id across two clients isolates SSE/cancel/checkpoint by run_id,
    and ACKing an older run never deletes a newer run's RunLog."""
    store = RunScopedSessionStore()
    clock_now = 1000.0
    client = _build_client(tmp_path, session_store=store, chat_clock=lambda: clock_now)
    _stub_provider_adapter(client, reply="client-a-secret-reply")

    # Client A finishes run_a on s_shared and leaves its checkpoint un-ACKed.
    _authenticate_client(client, "client-a")
    disp_a = client.post(
        "/api/chat/sessions",
        json={"session_id": "s_shared", "message": "A 的问题"},
    )
    assert disp_a.status_code == 202
    run_a = disp_a.json()["run_id"]
    _wait_for_checkpoint(client, "s_shared", run_a)

    # Client B starts run_b on the SAME session_id while run_a's checkpoint still exists.
    clock_now += 31.0
    _stub_provider_adapter(client, reply="client-b-secret-reply")
    _authenticate_client(client, "client-b")
    disp_b = client.post(
        "/api/chat/sessions",
        json={"session_id": "s_shared", "message": "B 的问题"},
    )
    assert disp_b.status_code == 202
    run_b = disp_b.json()["run_id"]
    _wait_for_checkpoint(client, "s_shared", run_b)

    # Client A MUST NOT read Client B's SSE stream, checkpoint, or cancel run_b.
    _authenticate_client(client, "client-a")
    assert client.get("/api/stream/s_shared", params={"run_id": run_b}).status_code == 404
    assert (
        client.get(f"/api/chat/sessions/s_shared/runs/{run_b}/checkpoint").status_code == 404
    )
    assert (
        client.post(f"/api/chat/sessions/s_shared/runs/{run_b}/cancel").status_code == 404
    )

    # Client A ACKs its older run_a -> MUST NOT drop Client B's newer run_b RunLog.
    assert (
        client.delete(f"/api/chat/sessions/s_shared/runs/{run_a}/checkpoint").status_code == 204
    )
    assert client.app.state.container.run_log.has_run("s_shared", run_b) is True

    # Client B still reads its own SSE stream & checkpoint, and cannot access run_a.
    _authenticate_client(client, "client-b")
    assert (
        client.get(f"/api/chat/sessions/s_shared/runs/{run_a}/checkpoint").status_code == 404
    )
    events_b = _stream_events(client, "s_shared", run_id=run_b)
    assert any(
        e.get("event") == "assistant.completed"
        and e.get("data", {}).get("reply") == "client-b-secret-reply"
        for e in events_b
    )
    assert (
        client.delete(f"/api/chat/sessions/s_shared/runs/{run_b}/checkpoint").status_code == 204
    )
    assert client.app.state.container.run_log.has_run("s_shared", run_b) is False


def test_client_mode_legacy_import_and_forward_compatible_snapshot(tmp_path: Path) -> None:
    """Client mode exposes read-only legacy import scoped by cookie and ignores unknown snapshot fields."""
    from app.agent.runtime.session_state import AgentSessionState, AgentTurn
    from app.infra.db.local.session_store import InMemorySessionStateRepository

    store = RunScopedSessionStore()
    legacy = InMemorySessionStateRepository()
    tiny_png = (
        "data:image/png;base64,"
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
    legacy.seed(
        AgentSessionState(
            session_id="s_legacy_1",
            client_id="owner-a",
            status="completed",
            intent="search",
            turns=[
                AgentTurn(
                    role="user",
                    content="这是一份成绩图",
                    payload={"images": [{"id": "img_1", "url": tiny_png, "name": "score.png"}]},
                ),
                AgentTurn(role="assistant", content="已识别成绩。"),
            ],
            working_memory={"reply": "已识别成绩。"},
        )
    )
    legacy.set_session_pinned("s_legacy_1", pinned=True, client_id="owner-a")

    client = _build_client(tmp_path, session_store=store)
    client.app.state.container.legacy_session_store = legacy
    _stub_provider_adapter(client, reply="继续回答")

    cap = client.get("/api/capabilities")
    assert cap.status_code == 200
    assert cap.json()["legacy_import_available"] is True

    # Foreign client sees empty list and 404 on detail.
    _authenticate_client(client, "owner-b")
    assert client.get("/api/chat/legacy-sessions").json() == []
    assert client.get("/api/chat/legacy-sessions/s_legacy_1").status_code == 404

    # Owner imports full snapshot including inline base64 image and pin metadata.
    _authenticate_client(client, "owner-a")
    listing = client.get("/api/chat/legacy-sessions")
    assert listing.status_code == 200
    assert len(listing.json()) == 1
    assert listing.json()[0]["session_id"] == "s_legacy_1"
    assert listing.json()[0]["pinned_at"] is not None

    imported = client.get("/api/chat/legacy-sessions/s_legacy_1")
    assert imported.status_code == 200
    payload = imported.json()
    assert payload["state"]["client_id"] is None
    assert payload["state"]["turns"][0]["payload"]["images"][0]["url"] == tiny_png

    # Snapshot with unknown future fields is accepted (forward-compatible across deploys).
    future_snapshot = {
        **payload["state"],
        "future_schema_field": "v99",
        "turns": [
            {**t, "future_turn_meta": {"ok": True}} for t in payload["state"]["turns"]
        ],
    }
    disp = client.post(
        "/api/chat/sessions",
        json={
            "session_id": "s_legacy_1",
            "message": "继续追问",
            "session_snapshot": future_snapshot,
            "base_revision": 1,
        },
    )
    assert disp.status_code == 202
    cp = _wait_for_checkpoint(client, "s_legacy_1", disp.json()["run_id"])
    assert cp["revision"] == 2
    assert len(cp["detail"]["turns"]) == 4


def test_client_mode_survives_deploy_secret_rotation_and_ttl_expiry(
    tmp_path: Path, monkeypatch
) -> None:
    """Rotating SESSION_TOKEN_SECRET and restarting the backend (empty store + expired TTL)
    never loses client-stored history: browser re-mints a cookie and continues seamlessly."""
    # Deploy v1 with secret-v1.
    v1_dir = tmp_path / "v1"
    v1_dir.mkdir()
    monkeypatch.setenv("SESSION_TOKEN_SECRET", "v1-secret-key-0123456789abcdef0123456789")
    store_v1 = RunScopedSessionStore()
    client_v1 = _build_client(v1_dir, session_store=store_v1, authenticate_as=None)
    _stub_provider_adapter(client_v1, reply="v1 的历史回复")

    assert client_v1.post("/api/chat/identity").status_code == 200
    old_cookie = client_v1.cookies.get("arcadegent_cid")
    assert old_cookie

    disp1 = client_v1.post(
        "/api/chat/sessions",
        json={"session_id": "s_survive_deploy", "message": "60 天前的问题"},
    )
    assert disp1.status_code == 202
    run1 = disp1.json()["run_id"]
    cp1 = _wait_for_checkpoint(client_v1, "s_survive_deploy", run1)
    assert cp1["revision"] == 1
    assert (
        client_v1.delete(
            f"/api/chat/sessions/s_survive_deploy/runs/{run1}/checkpoint"
        ).status_code
        == 204
    )
    saved_snapshot = cp1["state"]
    saved_revision = cp1["revision"]

    # Deploy v2: brand-new process, empty store, rotated SESSION_TOKEN_SECRET.
    v2_dir = tmp_path / "v2"
    v2_dir.mkdir()
    monkeypatch.setenv("SESSION_TOKEN_SECRET", "v2-rotated-secret-fedcba9876543210fedcba")
    store_v2 = RunScopedSessionStore()
    client_v2 = _build_client(v2_dir, session_store=store_v2, authenticate_as=None)

    seen_messages: list[list[dict]] = []
    adapter_v2 = client_v2.app.state.container.react_runtime._provider_adapter

    async def recording_v2(*, instructions, messages, tools, runtime_hints=None, **kwargs):
        seen_messages.append(list(messages))
        return ModelResponse(
            text="v2 续聊回复",
            status="completed",
            protocol="responses",
            reported_model="stub-model",
        )

    adapter_v2.complete = recording_v2  # type: ignore[method-assign]

    # Attach the stale v1 cookie -> v2 rejects it with 401.
    client_v2.cookies.set("arcadegent_cid", old_cookie, domain="testserver.local")
    stale_attempt = client_v2.post(
        "/api/chat/sessions",
        json={
            "session_id": "s_survive_deploy",
            "message": "60 天后继续问",
            "session_snapshot": saved_snapshot,
            "base_revision": saved_revision,
        },
    )
    assert stale_attempt.status_code == 401

    # Browser's withIdentityRetry calls /api/chat/identity -> v2 mints a new cookie.
    reauth = client_v2.post("/api/chat/identity")
    assert reauth.status_code == 200
    assert reauth.cookies.get("arcadegent_cid") not in (None, old_cookie)

    # Retry with the IndexedDB snapshot -> full context preserved, revision advances to 2.
    disp2 = client_v2.post(
        "/api/chat/sessions",
        json={
            "session_id": "s_survive_deploy",
            "message": "60 天后继续问",
            "session_snapshot": saved_snapshot,
            "base_revision": saved_revision,
        },
    )
    assert disp2.status_code == 202
    cp2 = _wait_for_checkpoint(client_v2, "s_survive_deploy", disp2.json()["run_id"])
    assert cp2["revision"] == 2
    assert [t["content"] for t in cp2["detail"]["turns"]] == [
        "60 天前的问题",
        "v1 的历史回复",
        "60 天后继续问",
        "v2 续聊回复",
    ]
    prompt_text = "\n".join(str(m.get("content", "")) for m in seen_messages[0])
    assert "60 天前的问题" in prompt_text
    assert "v1 的历史回复" in prompt_text

