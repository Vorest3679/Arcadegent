"""Shared fixtures and helpers for FastAPI integration tests."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

from app.agent.llm.provider_adapter import ModelResponse
from app.api.client_identity import CLIENT_COOKIE_NAME
from app.infra.db.local.session_store import InMemorySessionStateRepository
from app.infra.db.protocols import SessionStateRepository
from app.services.chat.chat_rate_limit import ChatRateLimiter


def _stub_provider_adapter(client: TestClient, reply: str = "stubbed model reply") -> None:
    """Replace the provider adapter with a deterministic model response."""
    adapter = client.app.state.container.react_runtime._provider_adapter

    async def fake_complete(*, instructions, messages, tools, runtime_hints=None, **kwargs):
        return ModelResponse(
            text=reply,
            status="completed",
            protocol="responses",
            reported_model="stub-model",
        )

    adapter.complete = fake_complete  # type: ignore[method-assign]


def _slow_provider(client: TestClient, *, delay_seconds: float = 5.0) -> None:
    """Replace the provider adapter with a slow response for cancel/concurrency tests."""
    adapter = client.app.state.container.react_runtime._provider_adapter

    async def slow_complete(*, instructions, messages, tools, runtime_hints=None, **kwargs):
        await asyncio.sleep(delay_seconds)
        return ModelResponse(text="too late", status="completed", protocol="responses")

    adapter.complete = slow_complete  # type: ignore[method-assign]


def _write_mock_amap_mcp_config(tmp_path: Path) -> Path:
    """Write a stdio MCP config directory pointing at the mock AMap fixture server."""
    mcp_dir = tmp_path / "mcp_servers"
    mcp_dir.mkdir(exist_ok=True)
    fixture_server = Path(__file__).resolve().parents[2] / "fixtures" / "mock_amap_mcp_server.py"
    (mcp_dir / "amap.json").write_text(
        json.dumps(
            {
                "command": sys.executable,
                "args": [str(fixture_server)],
                "select_tools": {"route": "maps_direction_walking"},
            }
        ),
        encoding="utf-8",
    )
    return mcp_dir


def _seed_data(path: Path) -> None:
    rows = [
        {
            "source": "bemanicn",
            "id": 10,
            "source_url": "https://map.bemanicn.com/s/10",
            "name": "Gamma Arcade",
            "address": "Test Address",
            "province_code": "110000000000",
            "province_name": "Beijing",
            "city_code": "110100000000",
            "city_name": "Beijing",
            "county_code": "110101000000",
            "county_name": "Dongcheng",
            "updated_at": "2026-02-20T00:00:00Z",
            "longitude_wgs84": 116.397428,
            "latitude_wgs84": 39.90923,
            "arcades": [{"title_name": "CHUNITHM", "quantity": 2}],
        }
    ]
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False))
            handle.write("\n")


def _clear_mcp_env() -> None:
    for name in (
        "MCP_SERVERS_DIR",
        "MCP_DEFAULT_TIMEOUT_SECONDS",
        "MCP_ALLOW_UNTRUSTED_STDIO",
    ):
        os.environ.pop(name, None)


def _clear_llm_env() -> None:
    for name in (
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "LLM_TIMEOUT_SECONDS",
        "ASR_API_KEY",
        "ASR_BASE_URL",
        "ASR_ENABLED",
        "ASR_TIMEOUT_SECONDS",
        "ASR_MAX_AUDIO_BYTES",
        "ASR_MAX_DURATION_SECONDS",
        "ASR_REQUESTS_PER_MINUTE",
        "WEB_FETCH_API_KEY",
        "WEB_FETCH_BASE_URL",
        "WEB_FETCH_ENABLED",
        "WEB_FETCH_TIMEOUT_SECONDS",
        "WEB_FETCH_MAX_CONTENT_CHARS",
        "WEB_FETCH_MAX_TITLE_CHARS",
        "WEB_FETCH_MAX_RESPONSE_BYTES",
        "WEB_FETCH_REQUESTS_PER_MINUTE",
        "WEB_FETCH_MAX_CALLS_PER_RUN",
        "WEB_SEARCH_API_KEY",
        "WEB_SEARCH_BASE_URL",
        "WEB_SEARCH_ENABLED",
        "WEB_SEARCH_TIMEOUT_SECONDS",
        "WEB_SEARCH_DEFAULT_COUNT",
        "WEB_SEARCH_MAX_COUNT",
        "WEB_SEARCH_MAX_SUMMARY_CHARS",
        "WEB_SEARCH_MAX_RESPONSE_BYTES",
        "WEB_SEARCH_REQUESTS_PER_MINUTE",
        "WEB_SEARCH_MAX_CALLS_PER_RUN",
    ):
        os.environ.pop(name, None)


def _stream_events(
    client: TestClient,
    session_id: str,
    *,
    run_id: str,
    after_id: int | None = None,
) -> list[dict]:
    """Read a finished run's events through the SSE endpoint, parsed from data lines."""
    params: dict[str, str | int] = {"run_id": run_id}
    if after_id is not None:
        params["last_event_id"] = after_id
    response = client.get(f"/api/stream/{session_id}", params=params)
    assert response.status_code == 200
    # Every frame uses the default event name; business labels are in the JSON.
    assert {line for line in response.text.splitlines() if line.startswith("event: ")} <= {"event: message"}
    return [
        json.loads(line[len("data: "):])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def _authenticate_client(client: TestClient, client_id: str | None = None) -> str:
    """Attach a validly signed HttpOnly identity cookie to ``client`` and return its client_id."""
    identity = client.app.state.container.client_identity
    cid = client_id or identity.mint_client_id()
    client.cookies.set(CLIENT_COOKIE_NAME, identity.sign(cid))
    return cid


def _build_client(
    tmp_path: Path,
    *,
    rows: list[dict[str, object]] | None = None,
    session_store: SessionStateRepository | None = None,
    mcp_servers_dir: Path | None = None,
    cache_path: Path | None = None,
    chat_clock: Callable[[], float] | None = None,
    authenticate_as: str | None = "test-client",
) -> TestClient:
    data_path = tmp_path / ("shops_custom.jsonl" if rows is not None else "shops.jsonl")
    empty_mcp_dir = tmp_path / "mcp_empty"
    empty_mcp_dir.mkdir(exist_ok=True)
    if rows is not None:
        data_path.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )
    else:
        _seed_data(data_path)
    _clear_mcp_env()
    _clear_llm_env()
    os.environ["ARCADE_DATA_JSONL"] = str(data_path)
    os.environ["ARCADE_DATA_SOURCE"] = "jsonl"
    os.environ["ARCADE_GEO_CACHE_PATH"] = str(cache_path or (tmp_path / "arcade_geo_cache.json"))
    os.environ["LLM_API_KEY"] = ""
    os.environ["LLM_BASE_URL"] = "https://api.example.invalid/v1"
    os.environ["LLM_MODEL"] = "test-model"
    # Keep ASR off unless a test injects a fake provider client.
    os.environ["ASR_API_KEY"] = ""
    os.environ["ASR_ENABLED"] = "true"
    os.environ["ASR_MAX_AUDIO_BYTES"] = str(8 * 1024 * 1024)
    os.environ["ASR_MAX_DURATION_SECONDS"] = "120"
    os.environ["ASR_REQUESTS_PER_MINUTE"] = "15"
    # Keep web fetch off by default in integration tests unless a test injects
    # a fake client or explicitly opts in through env.
    os.environ["WEB_FETCH_ENABLED"] = "false"
    os.environ["WEB_FETCH_API_KEY"] = ""
    os.environ["WEB_FETCH_BASE_URL"] = "https://api.deepseek.com"
    os.environ["WEB_FETCH_TIMEOUT_SECONDS"] = "15"
    os.environ["WEB_FETCH_MAX_CONTENT_CHARS"] = "12000"
    os.environ["WEB_FETCH_MAX_TITLE_CHARS"] = "512"
    os.environ["WEB_FETCH_MAX_RESPONSE_BYTES"] = str(2 * 1024 * 1024)
    os.environ["WEB_FETCH_REQUESTS_PER_MINUTE"] = "20"
    os.environ["WEB_FETCH_MAX_CALLS_PER_RUN"] = "5"
    os.environ["WEB_SEARCH_ENABLED"] = "false"
    os.environ["WEB_SEARCH_API_KEY"] = ""
    os.environ["WEB_SEARCH_BASE_URL"] = ""
    os.environ["WEB_SEARCH_TIMEOUT_SECONDS"] = "15"
    os.environ["WEB_SEARCH_DEFAULT_COUNT"] = "10"
    os.environ["WEB_SEARCH_MAX_COUNT"] = "20"
    os.environ["WEB_SEARCH_MAX_SUMMARY_CHARS"] = "1000"
    os.environ["WEB_SEARCH_MAX_RESPONSE_BYTES"] = str(2 * 1024 * 1024)
    os.environ["WEB_SEARCH_REQUESTS_PER_MINUTE"] = "20"
    os.environ["WEB_SEARCH_MAX_CALLS_PER_RUN"] = "5"
    # Pin streaming off: a developer .env may enable it, but tests stub complete() only.
    os.environ["LLM_STREAM"] = "false"
    os.environ["AMAP_API_KEY"] = "test-amap-key"
    os.environ["TOMTOM_API_KEY"] = ""
    os.environ["GEOAPIFY_API_KEY"] = ""
    os.environ["MCP_SERVERS_DIR"] = str(mcp_servers_dir or empty_mcp_dir)
    if mcp_servers_dir is not None:
        # Mock stdio fixture server lives in an injected test directory.
        os.environ["MCP_ALLOW_UNTRUSTED_STDIO"] = "true"
    os.environ["SESSION_STORAGE"] = "memory"
    os.environ["SUPABASE_URL"] = ""
    os.environ["SUPABASE_SERVICE_ROLE_KEY"] = ""

    store = session_store or InMemorySessionStateRepository()
    import app.core.container as container_module

    original_build_session_repository = container_module._build_session_repository
    container_module._build_session_repository = lambda _settings: store

    from app.main import create_app

    try:
        client = TestClient(create_app())
        if chat_clock is not None:
            client.app.state.container.chat_rate_limiter = ChatRateLimiter(clock=chat_clock)
        client.__enter__()
        if authenticate_as is not None:
            _authenticate_client(client, authenticate_as)
    finally:
        container_module._build_session_repository = original_build_session_repository
    return client


def _build_client_with_rows(
    tmp_path: Path,
    rows: list[dict[str, object]],
    *,
    session_store: SessionStateRepository | None = None,
    cache_path: Path | None = None,
    chat_clock: Callable[[], float] | None = None,
) -> TestClient:
    return _build_client(
        tmp_path,
        rows=rows,
        session_store=session_store,
        cache_path=cache_path,
        chat_clock=chat_clock,
    )


def _wait_for_session_status(
    client: TestClient,
    session_id: str,
    expected_status: str,
    *,
    timeout_seconds: float = 3.0,
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_seconds
    last_payload: dict[str, object] | None = None
    while time.monotonic() < deadline:
        resp = client.get(f"/api/chat/sessions/{session_id}")
        if resp.status_code == 200:
            payload = resp.json()
            if isinstance(payload, dict):
                last_payload = payload
                if payload.get("status") == expected_status:
                    return payload
        time.sleep(0.05)
    raise AssertionError(
        f"session '{session_id}' did not reach status '{expected_status}', last_payload={last_payload}"
    )
