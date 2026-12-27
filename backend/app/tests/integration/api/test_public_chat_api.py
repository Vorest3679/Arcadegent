"""Integration tests for Public Chat API v1 (/api/v1/chat)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.agent.llm.llm_config import LLMConfig
from app.agent.llm.provider_adapter import ModelResponse, ModelToolCall, ProviderAdapter
from app.agent.llm.streaming import StreamDone, StreamEvent, TextDelta
from app.agent.plugins import CoreConfig
from app.agent.runtime.session_state import AgentSessionState, AgentTurn
from app.agent.tools.mcp_gateway import MCPToolGateway
from app.core.config import Settings
from app.core.container import build_container
from app.domain.arcade.plugin import ArcadeConfig
from app.infra.observability.logger import PrivacyFormatter
from app.main import create_app
from app.protocol.public_api import PublicChatRequest
from app.services.chat.public_chat_service import PublicRequestIdConflictError
from app.services.security.public_api_auth import (
    DEEPSEEK_PUBLIC_BASE_URL,
    DEEPSEEK_PUBLIC_MODEL,
    ApiKeyLease,
    InvalidPublicApiKeyError,
    PublicApiUpstreamUnavailableError,
)
from backend.app.tests.integration.support._api_test_support import (
    InMemorySessionStateRepository,
    _authenticate_client,
    _clear_llm_env,
    _clear_mcp_env,
    _seed_data,
)

KEY_A = "sk-canary-partner-a-secret-987654321"
KEY_B = "sk-canary-partner-b-secret-123456789"


def _auth_headers(key: str = KEY_A) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _parse_sse(text: str) -> list[tuple[int | None, dict[str, Any]]]:
    events: list[tuple[int | None, dict[str, Any]]] = []
    current_id: int | None = None
    for line in text.splitlines():
        if line.startswith("id: "):
            current_id = int(line[len("id: "):].strip())
        elif line.startswith("data: "):
            events.append((current_id, json.loads(line[len("data: "):])))
            current_id = None
    return events


class _StubPublicProvider(ProviderAdapter):
    """Deterministic ProviderAdapter stub honoring ApiKeyLease and on_response."""

    def __init__(
        self,
        *,
        lease: ApiKeyLease,
        stream: bool,
        on_response: Callable[[ModelResponse], None],
        handler: Callable[[list[dict[str, Any]], int, str], Any],
        observed_leases: list[ApiKeyLease],
        observed_keys: list[str],
    ) -> None:
        config = LLMConfig(
            api_key="",
            base_url=DEEPSEEK_PUBLIC_BASE_URL,
            model=DEEPSEEK_PUBLIC_MODEL,
            timeout_seconds=10.0,
            temperature=0.2,
            max_tokens=1024,
            context_window_tokens=131072,
            stream=stream,
        )
        super().__init__(config, api_key_provider=lease.get_secret_or_none, on_response=on_response)
        self._lease = lease
        self._handler = handler
        self._call_count = 0
        self._observed_leases = observed_leases
        self._observed_keys = observed_keys
        self._observed_leases.append(lease)

    async def complete(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        runtime_hints: dict[str, Any] | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        session_id: str | None = None,
    ) -> ModelResponse:
        self._call_count += 1
        secret = self._lease.get_secret()
        self._observed_keys.append(secret)
        result = self._handler(messages, self._call_count, secret)
        if asyncio.iscoroutine(result):
            result = await result
        return self._finish_response(result, 0.0, "chat_completions")

    async def stream(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        runtime_hints: dict[str, Any] | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        session_id: str | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self._call_count += 1
        secret = self._lease.get_secret()
        self._observed_keys.append(secret)
        result = self._handler(messages, self._call_count, secret)
        if asyncio.iscoroutine(result):
            result = await result
        response = self._finish_response(result, 0.0, "chat_completions")
        if response.text and not response.error:
            half = max(1, len(response.text) // 2)
            yield TextDelta(text=response.text[:half])
            if response.text[half:]:
                yield TextDelta(text=response.text[half:])
        yield StreamDone(response=response)


def _build_public_client(
    tmp_path: Path,
    *,
    session_store: InMemorySessionStateRepository | None = None,
    preflight_fn=None,
    model_handler: Callable[[list[dict[str, Any]], int, str], Any] | None = None,
    public_api_enabled: bool = True,
    requests_per_minute: int = 60,
    max_streams_per_principal: int = 4,
    sync_timeout_seconds: float = 10.0,
) -> tuple[TestClient, list[ApiKeyLease], list[str], list[str]]:
    _clear_mcp_env()
    _clear_llm_env()
    empty_mcp_dir = tmp_path / "mcp_empty"
    empty_mcp_dir.mkdir(exist_ok=True)
    data_path = tmp_path / "shops.jsonl"
    _seed_data(data_path)
    os.environ["ARCADE_DATA_SOURCE"] = "jsonl"
    os.environ["ARCADE_DATA_JSONL"] = str(data_path)
    os.environ["SESSION_STORAGE"] = "memory"
    os.environ["SUPABASE_URL"] = ""
    os.environ["SUPABASE_SERVICE_ROLE_KEY"] = ""
    os.environ["LLM_API_KEY"] = ""
    os.environ["MCP_SERVERS_DIR"] = str(empty_mcp_dir)
    os.environ["AMAP_API_KEY"] = ""
    store = session_store or InMemorySessionStateRepository()
    observed_leases: list[ApiKeyLease] = []
    observed_keys: list[str] = []
    preflight_calls: list[str] = []

    async def default_preflight(secret: str, timeout: float) -> None:
        preflight_calls.append(secret)

    def default_handler(messages: list[dict[str, Any]], call_no: int, secret: str) -> ModelResponse:
        return ModelResponse(
            text="北京东城区推荐 Gamma Arcade。",
            status="completed",
            protocol="chat_completions",
            usage={
                "input_tokens": 100,
                "output_tokens": 25,
                "total_tokens": 125,
                "cached_input_tokens": 10,
            },
        )

    handler = model_handler or default_handler

    def factory(lease: ApiKeyLease, stream: bool, on_response: Callable[[ModelResponse], None]) -> ProviderAdapter:
        return _StubPublicProvider(
            lease=lease,
            stream=stream,
            on_response=on_response,
            handler=handler,
            observed_leases=observed_leases,
            observed_keys=observed_keys,
        )

    settings = Settings(
        env="test",
        arcade_data_source="jsonl",
        data_jsonl_path=data_path,
        session_storage="memory",
        supabase_url="",
        supabase_service_role_key="",
        llm_api_key="sk-server-host-key-must-never-be-used",
        llm_context_window_tokens=131072,
        public_api_enabled=public_api_enabled,
        public_api_principal_pepper="test-public-pepper-001",
        public_api_requests_per_minute=requests_per_minute,
        public_api_max_streams_per_principal=max_streams_per_principal,
        public_api_max_streams_per_ip=max(8, max_streams_per_principal),
        public_api_sync_timeout_seconds=sync_timeout_seconds,
        sse_keepalive_seconds=0.05,
        arcade_geo_cache_path=tmp_path / "geo_cache.json",
    )
    app = create_app()
    app.state.settings = settings
    app.state.container = build_container(
        settings,
        plugin_configs={"core": CoreConfig(), "arcade": ArcadeConfig()},
        session_store=store,
        mcp_tool_gateway=MCPToolGateway(servers=[]),
        public_api_preflight_fn=preflight_fn or default_preflight,
        public_api_provider_factory=factory,
    )
    client = TestClient(app)
    client.__enter__()
    return client, observed_leases, observed_keys, preflight_calls


def test_public_auth_disabled_preflight_and_forbidden_fields(tmp_path: Path) -> None:
    client, _, _, _ = _build_public_client(tmp_path, public_api_enabled=False)
    res = client.post("/api/v1/chat", headers=_auth_headers(), json={"message": "hello"})
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "public_api_disabled"
    assert res.headers["cache-control"] == "no-store"

    # Missing Bearer header & browser cookie cannot bypass.
    client2, _, _, _ = _build_public_client(tmp_path)
    _authenticate_client(client2, "browser-cookie-owner")
    unauth = client2.post("/api/v1/chat", json={"message": "hello"})
    assert unauth.status_code == 401
    assert unauth.headers["www-authenticate"] == "Bearer"
    assert unauth.json() == {
        "protocol_version": 1,
        "error": {"code": "invalid_api_key", "message": "提供的 DeepSeek API Key 无效或已失效。"},
    }

    # Forbidden fields (client_id, model, base_url, provider) -> 422 PublicErrorResponse.
    for extra in (
        {"client_id": "k_spoof"},
        {"model": "gpt-4o"},
        {"base_url": "https://evil.example"},
        {"provider": "openai"},
    ):
        bad = client2.post("/api/v1/chat", headers=_auth_headers(), json={"message": "hello", **extra})
        assert bad.status_code == 422
        body = bad.json()
        assert body["protocol_version"] == 1
        assert body["error"]["code"] == "invalid_request"
        assert "detail" not in body

    # Preflight 401 rejects before creating a session.
    store = InMemorySessionStateRepository()

    async def reject_preflight(secret: str, timeout: float) -> None:
        raise InvalidPublicApiKeyError()

    client3, _, _, _ = _build_public_client(tmp_path, session_store=store, preflight_fn=reject_preflight)
    denied = client3.post("/api/v1/chat", headers=_auth_headers(), json={"message": "hello"})
    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "invalid_api_key"
    assert store._states == {}

    # Preflight upstream 5xx -> 503 upstream_unavailable.
    async def broken_preflight(secret: str, timeout: float) -> None:
        raise PublicApiUpstreamUnavailableError()

    client4, _, _, _ = _build_public_client(tmp_path, preflight_fn=broken_preflight)
    down = client4.post("/api/v1/chat", headers=_auth_headers(), json={"message": "hello"})
    assert down.status_code == 503
    assert down.json()["error"]["code"] == "upstream_unavailable"


def test_sync_chat_relay_revokes_lease_isolates_sessions_and_zero_leaks(tmp_path: Path) -> None:
    store = InMemorySessionStateRepository()
    client, leases, used_keys, preflight_calls = _build_public_client(tmp_path, session_store=store)

    log_records: list[str] = []

    class _CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            log_records.append(PrivacyFormatter("%(name)s | %(message)s").format(record))

    capture = _CaptureHandler()
    root_logger = logging.getLogger()
    root_logger.addHandler(capture)
    try:
        res = client.post(
            "/api/v1/chat",
            headers=_auth_headers(KEY_A),
            json={
                "protocol_version": 1,
                "message": "北京东城区有什么机厅？",
                "intent": "search",
                "location": {"lng": 116.397428, "lat": 39.90923},
                "page_size": 5,
                "reasoning_effort": "medium",
            },
        )
        assert res.status_code == 200
        assert res.headers["cache-control"] == "no-store"
        body = res.json()
        assert body["protocol_version"] == 1
        assert body["status"] == "completed"
        assert body["error"] is None
        assert body["result"]["reply"] == "北京东城区推荐 Gamma Arcade。"
        assert body["result"]["reply_source"] == "model"
        assert "client_location" not in body["result"]
        assert "destination" not in body["result"]
        assert body["usage"] == {
            "prompt_tokens": 100,
            "completion_tokens": 25,
            "total_tokens": 125,
            "cache_hit_tokens": 10,
            "calls": 1,
        }

        # Caller's key was relayed (never server's host key) and revoked on completion.
        assert used_keys == [KEY_A]
        assert len(preflight_calls) == 1
        assert len(leases) == 1 and leases[0].active is False

        session_id = body["session_id"]
        run_id = body["run_id"]

        # Stored owner is derived principal k_<hex>, never the plaintext key.
        raw_state = store.get_session_unscoped(session_id)
        assert raw_state is not None
        assert raw_state.client_id is not None and raw_state.client_id.startswith("k_")
        assert KEY_A not in json.dumps(raw_state.__dict__, default=str, ensure_ascii=False)

        # Same key can read session and continue conversation (preflight cached).
        snap = client.get(f"/api/v1/chat/sessions/{session_id}", headers=_auth_headers(KEY_A))
        assert snap.status_code == 200
        snap_body = snap.json()
        assert snap_body["status"] == "completed"
        assert snap_body["result"]["reply"] == "北京东城区推荐 Gamma Arcade。"
        assert snap_body["usage"]["total_tokens"] == 125

        follow = client.post(
            "/api/v1/chat",
            headers=_auth_headers(KEY_A),
            json={"session_id": session_id, "message": "还有别的吗？"},
        )
        assert follow.status_code == 200
        assert follow.json()["session_id"] == session_id
        assert len(preflight_calls) == 1  # Still within preflight cache TTL!

        # Different key gets 404 on session read, events, cancel, and continue.
        assert client.get(f"/api/v1/chat/sessions/{session_id}", headers=_auth_headers(KEY_B)).status_code == 404
        assert (
            client.get(
                f"/api/v1/chat/sessions/{session_id}/runs/{run_id}/events",
                headers=_auth_headers(KEY_B),
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/v1/chat/sessions/{session_id}/runs/{run_id}/cancel",
                headers=_auth_headers(KEY_B),
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/v1/chat",
                headers=_auth_headers(KEY_B),
                json={"session_id": session_id, "message": "偷看"},
            ).status_code
            == 404
        )

        # Canary leak assertions across responses and logs.
        combined = "\n".join(log_records) + json.dumps(body, ensure_ascii=False) + json.dumps(snap_body, ensure_ascii=False)
        assert KEY_A not in combined
        assert KEY_B not in combined
        assert "sk-server-host-key-must-never-be-used" not in combined
        assert "working_memory" not in json.dumps(snap_body, ensure_ascii=False)
        assert "client_id" not in json.dumps(snap_body, ensure_ascii=False)
    finally:
        root_logger.removeHandler(capture)


def test_streaming_chat_emits_deltas_tool_usage_result_and_supports_replay(tmp_path: Path) -> None:
    def multi_step_handler(messages: list[dict[str, Any]], call_no: int, secret: str) -> ModelResponse:
        if call_no == 1:
            return ModelResponse(
                text="先查询北京机厅",
                tool_calls=[
                    ModelToolCall(
                        call_id="call_invoke_1",
                        name="invoke_worker",
                        arguments={"worker": "search_worker", "task": "查找 Gamma Arcade"},
                    )
                ],
                status="completed",
                protocol="chat_completions",
                usage={"input_tokens": 50, "output_tokens": 10, "total_tokens": 60, "cached_input_tokens": 5},
            )
        if call_no == 2:
            return ModelResponse(
                tool_calls=[
                    ModelToolCall(
                        call_id="call_pub_1",
                        name="db_query_tool",
                        arguments={"shop_name": "Gamma Arcade", "page": 1, "page_size": 3},
                    )
                ],
                status="completed",
                protocol="chat_completions",
                usage={"input_tokens": 80, "output_tokens": 15, "total_tokens": 95, "cached_input_tokens": 10},
            )
        if call_no == 3:
            return ModelResponse(
                text="已找到 Gamma Arcade。",
                status="completed",
                protocol="chat_completions",
                usage={"input_tokens": 40, "output_tokens": 10, "total_tokens": 50, "cached_input_tokens": 5},
            )
        return ModelResponse(
            text="查到了 Gamma Arcade，有 CHUNITHM。",
            status="completed",
            protocol="chat_completions",
            usage={"input_tokens": 140, "output_tokens": 30, "total_tokens": 170, "cached_input_tokens": 40},
        )

    client, leases, used_keys, _ = _build_public_client(tmp_path, model_handler=multi_step_handler)
    res = client.post(
        "/api/v1/chat",
        headers=_auth_headers(KEY_A),
        json={"message": "帮我查 Gamma", "stream": True},
    )
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["x-accel-buffering"] == "no"

    frames = _parse_sse(res.text)
    names = [evt["event"] for _, evt in frames]
    assert "run.state" in names
    assert "message.delta" in names
    assert "tool" in names
    assert "usage" in names
    assert "message.completed" in names
    assert names[-1] == "result"
    # Worker internal events must never cross the public SSE stream.
    assert not any(name.startswith("worker.") or name == "subagent.changed" for name in names)

    tool_events = [evt["data"] for _, evt in frames if evt["event"] == "tool"]
    assert any(t["name"] == "db_query_tool" and t["status"] == "started" for t in tool_events)
    assert any(t["name"] == "db_query_tool" and t["status"] == "completed" for t in tool_events)
    assert all("arguments" not in t and "result" not in t and "worker_run_id" not in t for t in tool_events)

    # Both main agent and spawned worker calls used the caller's key (4 calls total).
    assert used_keys == [KEY_A, KEY_A, KEY_A, KEY_A]
    usage_events = [evt["data"] for _, evt in frames if evt["event"] == "usage"]
    assert len(usage_events) == 4
    assert usage_events[-1] == {
        "prompt_tokens": 310,
        "completion_tokens": 65,
        "total_tokens": 375,
        "cache_hit_tokens": 60,
        "calls": 4,
    }

    final_id, final_evt = frames[-1]
    assert final_evt["data"]["status"] == "completed"
    assert final_evt["data"]["result"]["reply"] == "查到了 Gamma Arcade，有 CHUNITHM。"
    assert "client_location" in final_evt["data"]["result"]
    assert "destination" in final_evt["data"]["result"]
    assert final_evt["data"]["usage"]["total_tokens"] == 375
    assert KEY_A not in res.text
    assert leases[0].active is False

    # Replay via GET .../events with Last-Event-ID resumes cleanly without duplicates.
    session_id = final_evt["session_id"]
    run_id = final_evt["run_id"]
    mid_id = frames[len(frames) // 2][0]
    assert mid_id is not None
    replay = client.get(
        f"/api/v1/chat/sessions/{session_id}/runs/{run_id}/events",
        headers={**_auth_headers(KEY_A), "Last-Event-ID": str(mid_id)},
    )
    assert replay.status_code == 200
    replayed_frames = _parse_sse(replay.text)
    assert all(eid is not None and eid > mid_id for eid, _ in replayed_frames)
    assert replayed_frames[-1][1]["event"] == "result"

    # Replaying from final result id yields no duplicate events.
    assert final_id is not None
    replay_end = client.get(
        f"/api/v1/chat/sessions/{session_id}/runs/{run_id}/events",
        headers={**_auth_headers(KEY_A), "Last-Event-ID": str(final_id)},
    )
    assert replay_end.status_code == 200
    assert _parse_sse(replay_end.text) == []


def test_idempotency_conflict_and_upstream_error_codes(tmp_path: Path) -> None:
    calls = [0]

    def counting_handler(messages: list[dict[str, Any]], call_no: int, secret: str) -> ModelResponse:
        calls[0] += 1
        return ModelResponse(text="幂等回复", status="completed", protocol="chat_completions")

    client, leases, _, _ = _build_public_client(tmp_path, model_handler=counting_handler)
    first = client.post(
        "/api/v1/chat",
        headers=_auth_headers(KEY_A),
        json={"request_id": "req_idem_001", "message": "查机厅"},
    )
    assert first.status_code == 200
    second = client.post(
        "/api/v1/chat",
        headers=_auth_headers(KEY_A),
        json={"request_id": "req_idem_001", "message": "查机厅"},
    )
    assert second.status_code == 200
    assert second.json()["session_id"] == first.json()["session_id"]
    assert second.json()["run_id"] == first.json()["run_id"]
    assert calls[0] == 1  # Provider called only once!
    assert len(leases) == 1 and leases[0].active is False

    conflict = client.post(
        "/api/v1/chat",
        headers=_auth_headers(KEY_A),
        json={"request_id": "req_idem_001", "message": "不同的问题"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "request_id_conflict"

    # Upstream 401 mid-run (structured status_code) -> HTTP 401 invalid_api_key + invalidates preflight cache.
    def auth_error_handler(messages: list[dict[str, Any]], call_no: int, secret: str) -> ModelResponse:
        return ModelResponse(
            status="failed",
            error={"type": "http_error", "status_code": 401, "message": "upstream auth rejected"},
        )

    client_401, _, _, preflight_calls = _build_public_client(tmp_path, model_handler=auth_error_handler)
    r1 = client_401.post("/api/v1/chat", headers=_auth_headers(KEY_A), json={"message": "hi"})
    assert r1.status_code == 401
    assert r1.json()["error"]["code"] == "invalid_api_key"
    # Second request must re-run preflight because cache was invalidated.
    client_401.post("/api/v1/chat", headers=_auth_headers(KEY_A), json={"message": "hi again"})
    assert len(preflight_calls) == 2

    # Upstream 402 (structured status_code) -> HTTP 200 with status=failed & llm_insufficient_balance.
    def balance_handler(messages: list[dict[str, Any]], call_no: int, secret: str) -> ModelResponse:
        return ModelResponse(
            status="failed",
            error={"type": "http_error", "status_code": 402, "message": "quota exhausted"},
        )

    client_402, _, _, _ = _build_public_client(tmp_path, model_handler=balance_handler)
    r2 = client_402.post("/api/v1/chat", headers=_auth_headers(KEY_A), json={"message": "hi"})
    assert r2.status_code == 200
    assert r2.json()["status"] == "failed"
    assert r2.json()["error"]["code"] == "llm_insufficient_balance"


def test_sync_timeout_202_and_cancel_flow(tmp_path: Path) -> None:
    gate = asyncio.Event()

    async def slow_handler(messages: list[dict[str, Any]], call_no: int, secret: str) -> ModelResponse:
        await asyncio.sleep(0.25)
        return ModelResponse(text="慢速完成回复", status="completed", protocol="chat_completions")

    # Sync timeout triggers 202 without cancelling the run.
    client, leases, _, _ = _build_public_client(
        tmp_path,
        model_handler=slow_handler,
        sync_timeout_seconds=0.5,
    )
    # Override sync timeout lower than sleep for a fast deterministic test.
    client.app.state.container.public_chat_service._sync_timeout_seconds = 0.05
    res = client.post("/api/v1/chat", headers=_auth_headers(KEY_A), json={"message": "慢请求"})
    assert res.status_code == 202
    accepted = res.json()
    assert accepted["status"] in {"pending", "running"}
    session_id = accepted["session_id"]
    run_id = accepted["run_id"]

    # Wait briefly by replaying the event stream to completion.
    stream_res = client.get(
        f"/api/v1/chat/sessions/{session_id}/runs/{run_id}/events",
        headers=_auth_headers(KEY_A),
    )
    assert stream_res.status_code == 200
    frames = _parse_sse(stream_res.text)
    assert frames[-1][1]["event"] == "result"
    assert frames[-1][1]["data"]["status"] == "completed"
    assert frames[-1][1]["data"]["result"]["reply"] == "慢速完成回复"
    assert leases[0].active is False

    # Cancel flow on a blocked run.
    async def blocking_handler(messages: list[dict[str, Any]], call_no: int, secret: str) -> ModelResponse:
        await asyncio.sleep(10.0)
        return ModelResponse(text="never", status="completed")

    client2, leases2, _, _ = _build_public_client(tmp_path, model_handler=blocking_handler)
    client2.app.state.container.public_chat_service._sync_timeout_seconds = 0.05
    accepted2 = client2.post("/api/v1/chat", headers=_auth_headers(KEY_A), json={"message": "取消测试"})
    assert accepted2.status_code == 202
    sid2 = accepted2.json()["session_id"]
    rid2 = accepted2.json()["run_id"]

    # Busy session rejects concurrent submit with 409 session_busy.
    busy = client2.post(
        "/api/v1/chat",
        headers=_auth_headers(KEY_A),
        json={"session_id": sid2, "message": "并发冲突"},
    )
    assert busy.status_code == 409
    assert busy.json()["error"]["code"] == "session_busy"

    # Explicit cancel succeeds and is idempotent; lease is revoked.
    cancel1 = client2.post(f"/api/v1/chat/sessions/{sid2}/runs/{rid2}/cancel", headers=_auth_headers(KEY_A))
    assert cancel1.status_code == 200
    assert cancel1.json()["status"] == "cancelled"
    assert leases2[0].active is False

    cancel2 = client2.post(f"/api/v1/chat/sessions/{sid2}/runs/{rid2}/cancel", headers=_auth_headers(KEY_A))
    assert cancel2.status_code == 200
    assert cancel2.json()["status"] == "cancelled"
    _ = gate


def test_rate_limit_blocks_before_preflight_and_session_scrubs_compaction(tmp_path: Path) -> None:
    store = InMemorySessionStateRepository()
    client, _, _, preflight_calls = _build_public_client(
        tmp_path,
        session_store=store,
        requests_per_minute=2,
    )
    # 2 requests succeed, 3rd hits 429 BEFORE calling preflight.
    assert client.post("/api/v1/chat", headers=_auth_headers(KEY_A), json={"message": "1"}).status_code == 200
    assert client.post("/api/v1/chat", headers=_auth_headers(KEY_B), json={"message": "2"}).status_code == 200
    assert len(preflight_calls) == 2

    third = client.post(
        "/api/v1/chat",
        headers=_auth_headers("sk-canary-third-key-000000000"),
        json={"message": "3"},
    )
    assert third.status_code == 429
    assert third.json()["error"]["code"] == "rate_limited"
    assert "retry-after" in third.headers
    assert len(preflight_calls) == 2  # Preflight was NOT called on rate-limited request!

    # Seed a session containing compaction anchors and raw last_error; ensure public snapshot scrubs them.
    principal_a = client.app.state.container.public_api_auth.derive_principal(KEY_A)
    store.seed(
        AgentSessionState(
            session_id="s_pubscrub01",
            client_id=principal_a,
            status="failed",
            last_error="RAW_INTERNAL_TRACEBACK_SECRET",
            turns=[
                AgentTurn(role="user", content="公开提问"),
                AgentTurn(
                    role="user",
                    content="HIDDEN_COMPACTION_PROMPT",
                    payload={"compaction": {"id": "cmp_hidden", "status": "completed"}},
                ),
                AgentTurn(
                    role="assistant",
                    content="HIDDEN_COMPACTION_SUMMARY",
                    payload={"compaction": {"id": "cmp_hidden", "status": "completed"}},
                ),
                AgentTurn(role="assistant", content="公开回复", scope="conversation", payload={"final": True}),
            ],
            working_memory={"reply": "公开回复", "secret_key": "WORKING_MEM_SECRET"},
        )
    )
    # Fresh client with generous quota sharing the same store and pepper.
    client2, _, _, _ = _build_public_client(tmp_path, session_store=store, requests_per_minute=60)
    snap = client2.get("/api/v1/chat/sessions/s_pubscrub01", headers=_auth_headers(KEY_A))
    assert snap.status_code == 200
    raw = json.dumps(snap.json(), ensure_ascii=False)
    for forbidden in (
        "RAW_INTERNAL_TRACEBACK_SECRET",
        "HIDDEN_COMPACTION_PROMPT",
        "HIDDEN_COMPACTION_SUMMARY",
        "cmp_hidden",
        "WORKING_MEM_SECRET",
        KEY_A,
    ):
        assert forbidden not in raw, forbidden


def test_concurrent_same_request_id_deduplicates_across_awaits_and_shares_models_window(
    tmp_path: Path,
) -> None:
    calls = [0]

    def counting_handler(messages: list[dict[str, Any]], call_no: int, secret: str) -> ModelResponse:
        calls[0] += 1
        return ModelResponse(text="并发幂等回复", status="completed", protocol="chat_completions")

    async def preflight_with_window(secret: str, timeout: float) -> int:
        return 262144

    client, leases, _, _ = _build_public_client(
        tmp_path,
        model_handler=counting_handler,
        preflight_fn=preflight_with_window,
    )
    container = client.app.state.container
    service = container.public_chat_service
    auth = container.public_api_auth

    # Verify default provider factory reuses preflight context_window without re-fetching /models.
    from dataclasses import replace as dc_replace

    service._base_llm_config = dc_replace(service._base_llm_config, context_window_tokens=None)
    principal, probe_lease = auth.authenticate_for_chat(f"Bearer {KEY_A}")
    asyncio.run(auth.verify_lease(principal, probe_lease))
    ephemeral_adapter = service._default_provider_factory(probe_lease, False, lambda _r: None)
    assert ephemeral_adapter._config.context_window_tokens == 262144
    probe_lease.revoke()

    # Slow down dispatch across an await boundary so two concurrent submits truly overlap.
    original_dispatch = container.chat_runs.dispatch

    async def delayed_dispatch(*args, **kwargs):
        await asyncio.sleep(0.05)
        return await original_dispatch(*args, **kwargs)

    container.chat_runs.dispatch = delayed_dispatch  # type: ignore[method-assign]

    async def run_concurrent() -> None:
        req_same = PublicChatRequest(request_id="req_concurrent_01", message="并发同一请求")
        req_conflict = PublicChatRequest(request_id="req_concurrent_01", message="并发不同内容")
        lease_1 = ApiKeyLease(KEY_A)
        lease_2 = ApiKeyLease(KEY_A)
        lease_3 = ApiKeyLease(KEY_A)

        task_1 = asyncio.create_task(service.submit(principal=principal, lease=lease_1, request=req_same))
        # Yield once so task_1 enters delayed_dispatch while holding the inflight slot.
        await asyncio.sleep(0.01)
        task_2 = asyncio.create_task(service.submit(principal=principal, lease=lease_2, request=req_same))

        # Third concurrent request with same request_id but different payload fails immediately with conflict.
        try:
            await service.submit(principal=principal, lease=lease_3, request=req_conflict)
            raise AssertionError("expected PublicRequestIdConflictError")
        except PublicRequestIdConflictError:
            assert lease_3.active is False

        (sid1, rid1, dedup1), (sid2, rid2, dedup2) = await asyncio.gather(task_1, task_2)
        assert sid1 == sid2
        assert rid1 == rid2
        assert dedup1 is False
        assert dedup2 is True
        assert lease_2.active is False

        # Wait for the single background run to complete and revoke lease_1.
        await container.run_manager.wait(sid1, rid1, timeout=5.0)
        assert lease_1.active is False

    asyncio.run(run_concurrent())
    assert calls[0] == 1
    assert len(leases) == 1
