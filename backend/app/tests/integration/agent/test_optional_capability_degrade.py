"""Optional capability degradation: missing LLM key and missing AMap key.

Issue #9 follow-ups:

* A missing ``LLM_API_KEY`` must produce a Chinese setup guidance reply with a
  stable ``provider_not_configured`` error type instead of an English technical
  error.
* A missing ``AMAP_API_KEY`` (without an explicit ``MCP_SERVERS_DIR``) must skip
  the bundled AMap MCP server entirely so startup does not wait for a remote
  discovery timeout; ``route_plan_tool`` still degrades through the REST path.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.llm.provider_adapter import ERROR_PROVIDER_NOT_CONFIGURED
from app.agent.plugins import CoreConfig, resolve_plugin_resources
from app.agent.tools.mcp.client_manager import MCPClientManager
from app.core.config import Settings
from app.core.container import build_container
from app.domain.arcade.plugin import AMapSettings, ArcadeConfig, ArcadePlugin
from app.infra.db.local import InMemorySessionStateRepository
from backend.app.tests.integration.support._api_test_support import (
    _build_client,
    _stream_events,
)

_GUIDANCE_MARKERS = ("LLM_API_KEY", "智能问答")


def _empty_data(path: Path) -> Path:
    path.write_text(
        json.dumps({"source": "fixture", "id": 1, "name": "Alpha"}) + "\n",
        encoding="utf-8",
    )
    return path


def _build_container(tmp_path: Path, arcade: ArcadeConfig):
    data_path = _empty_data(tmp_path / "shops.jsonl")
    settings = Settings(
        arcade_data_source="jsonl",
        data_jsonl_path=data_path,
        arcade_geo_cache_path=tmp_path / "geo.json",
        session_storage="memory",
        supabase_url="",
        supabase_service_role_key="",
    )
    return build_container(
        settings,
        plugin_configs={"core": CoreConfig(), "arcade": arcade},
        session_store=InMemorySessionStateRepository(),
    )


# -- A. Missing LLM key ---------------------------------------------------------


def test_missing_llm_key_returns_chinese_guidance_not_technical_error(tmp_path: Path) -> None:
    client = _build_client(tmp_path)  # LLM_API_KEY is empty

    response = client.post("/api/chat", json={"client_id": "test-client", "message": "你好"})

    assert response.status_code == 200
    body = response.json()
    reply = body["reply"]
    assert "请求已处理，但工具执行失败" not in reply
    assert "llm provider" not in reply.lower()
    assert all(marker in reply for marker in _GUIDANCE_MARKERS)

    detail = client.get(f"/api/chat/sessions/{body['session_id']}").json()
    assert detail["status"] == "failed"
    assert "llm provider" not in detail["last_error"].lower()
    assert any(marker in detail["last_error"] for marker in (*_GUIDANCE_MARKERS, "模型服务"))

    events = _stream_events(client, body["session_id"], run_id=body["run_id"])
    failed = next(event for event in events if event["event"] == "session.failed")
    assert failed["data"]["model_error"]["type"] == ERROR_PROVIDER_NOT_CONFIGURED
    assert "llm provider" not in failed["data"]["error"].lower()
    assert "llm provider" not in failed["data"]["model_error"]["message"].lower()


def test_missing_llm_key_guidance_precedes_intent_fallbacks(tmp_path: Path) -> None:
    client = _build_client(tmp_path)  # LLM_API_KEY is empty

    response = client.post(
        "/api/chat",
        json={"client_id": "test-client", "message": "从人民广场怎么走到 Gamma Arcade"},
    )

    assert response.status_code == 200
    reply = response.json()["reply"]
    assert all(marker in reply for marker in _GUIDANCE_MARKERS)
    assert "起点" not in reply


def test_container_missing_llm_key_is_reported_as_provider_not_configured(tmp_path: Path) -> None:
    container = _build_container(tmp_path, ArcadeConfig())

    response = asyncio.run(
        container.react_runtime._provider_adapter.complete(
            instructions="system",
            messages=[{"role": "user", "content": "hi"}],
            tools=[],
        )
    )

    assert response.status == "failed"
    assert response.error is not None
    assert response.error["type"] == ERROR_PROVIDER_NOT_CONFIGURED
    assert "llm provider" not in response.error["message"].lower()


# -- B. Missing AMap key skips MCP discovery ------------------------------------


def test_resolved_resources_skip_amap_mcp_without_key_or_override(tmp_path: Path) -> None:
    default = ArcadePlugin.resolved_resources(ArcadeConfig())
    assert default.mcp_servers == ()

    with_key = ArcadePlugin.resolved_resources(
        ArcadeConfig(amap=AMapSettings(api_key=SecretStr("fake-amap-key")))
    )
    assert with_key.mcp_servers == ArcadePlugin.resources.mcp_servers

    explicit_dir = tmp_path / "custom_mcp"
    override = ArcadePlugin.resolved_resources(ArcadeConfig(mcp_servers_dir=explicit_dir))
    assert override.mcp_servers == (explicit_dir,)


def test_no_amap_key_omits_amap_mcp_server_and_does_not_discover(tmp_path: Path) -> None:
    container = _build_container(tmp_path, ArcadeConfig())
    gateway = container.tool_registry.providers()["mcp"]

    health = container.tool_registry.mcp_health()
    assert health == {"enabled": False, "discovered_tool_count": 0, "servers": {}}
    assert gateway.enabled is False
    assert "amap" not in health["servers"]

    plugins = {item["name"]: item for item in container.plugin_set.health()}
    assert plugins["arcade"]["secrets"]["amap.api_key"] == "missing"
    assert "route_plan_tool" in plugins["arcade"]["contributions"]["tools"]
    assert list(container.tool_registry.providers()) == ["mcp", "core", "arcade", "runtime"]

    discovered: list[str] = []

    async def record_list_tools(self, config):  # type: ignore[no-untyped-def]
        discovered.append(config.name)
        return []

    original = MCPClientManager.list_tools
    MCPClientManager.list_tools = record_list_tools  # type: ignore[method-assign]
    try:
        asyncio.run(container.tool_registry.refresh_tools())
    finally:
        MCPClientManager.list_tools = original  # type: ignore[method-assign]

    assert discovered == []


def test_amap_key_keeps_bundled_amap_mcp_server_configured(tmp_path: Path) -> None:
    container = _build_container(
        tmp_path,
        ArcadeConfig(amap=AMapSettings(api_key=SecretStr("fake-amap-key"))),
    )

    health = container.tool_registry.mcp_health()
    assert health["enabled"] is True
    amap = health["servers"]["amap"]
    assert amap["enabled"] is True
    assert amap["configured"] is True
    assert amap["discovered"] is False
    assert amap["url"] == "https://mcp.amap.com"
    assert "fake-amap-key" not in json.dumps(health)


def test_explicit_mcp_servers_dir_override_survives_missing_amap_key(tmp_path: Path) -> None:
    custom_dir = tmp_path / "custom_mcp"
    custom_dir.mkdir()
    (custom_dir / "custom.json").write_text(
        json.dumps({"transport": "sse", "url": "https://mcp.example.invalid/mcp"}),
        encoding="utf-8",
    )

    container = _build_container(tmp_path, ArcadeConfig(mcp_servers_dir=custom_dir))

    health = container.tool_registry.mcp_health()
    assert health["enabled"] is True
    assert list(health["servers"]) == ["custom"]
    assert health["servers"]["custom"]["configured"] is True
    assert "amap" not in health["servers"]


def test_route_plan_tool_degrades_cleanly_without_amap_mcp_or_key(tmp_path: Path) -> None:
    container = _build_container(tmp_path, ArcadeConfig())

    result = asyncio.run(
        container.tool_registry.execute(
            call_id="route-1",
            tool_name="route_plan_tool",
            allowed_tools=["route_plan_tool"],
            raw_arguments={
                "provider": "amap",
                "mode": "walking",
                "origin": {"lng": 121.455483, "lat": 31.229618},
                "destination": {"lng": 121.473024, "lat": 31.228048},
            },
        )
    )

    assert result.status == "failed"
    assert result.error_message == "route_unavailable: amap_key_missing"
    assert result.output["error"]["type"] == "runtime_error"


def test_zero_key_app_health_and_chat_endpoints_stay_consistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import create_app

    data_path = _empty_data(tmp_path / "public_sample.jsonl")
    for key, value in {
        "ARCADE_DATA_SOURCE": "jsonl",
        "ARCADE_DATA_JSONL": str(data_path),
        "ARCADE_GEO_CACHE_PATH": str(tmp_path / "geo_cache.json"),
        "SESSION_STORAGE": "memory",
        "LLM_API_KEY": "",
        "ASR_API_KEY": "",
        "WEB_FETCH_ENABLED": "true",
        "WEB_FETCH_API_KEY": "",
        "WEB_SEARCH_ENABLED": "true",
        "WEB_SEARCH_API_KEY": "",
        "AMAP_API_KEY": "",
        "TOMTOM_API_KEY": "",
        "GEOAPIFY_API_KEY": "",
        "SUPABASE_URL": "",
        "SUPABASE_ANON_KEY": "",
        "SUPABASE_SERVICE_ROLE_KEY": "",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("MCP_SERVERS_DIR", raising=False)

    with TestClient(create_app()) as client:
        assert client.get("/health").json() == {"status": "ok"}

        internal = client.get("/internal/health")
        assert internal.status_code == 200
        payload = internal.json()
        assert payload["status"] == "ok"
        assert payload["mcp"] == {"enabled": False, "discovered_tool_count": 0, "servers": {}}
        assert "amap" not in payload["mcp"]["servers"]
        assert list(payload["tool_providers"]) == ["mcp", "core", "arcade", "web_tools", "runtime"]
        assert payload["tool_providers"]["web_tools"]["available"] is False
        assert payload["tool_providers"]["web_tools"]["fetch_available"] is False
        assert payload["tool_providers"]["web_tools"]["search_available"] is False
        arcade_plugin = next(item for item in payload["plugins"] if item["name"] == "arcade")
        assert arcade_plugin["secrets"]["amap.api_key"] == "missing"
        assert "route_plan_tool" in arcade_plugin["contributions"]["tools"]
        web_tools_plugin = next(item for item in payload["plugins"] if item["name"] == "web_tools")
        assert web_tools_plugin["secrets"]["api_key"] == "missing"
        assert web_tools_plugin["secrets"]["search_api_key"] == "missing"
        assert web_tools_plugin["contributions"]["tools"] == ["web_fetch", "web_search"]
        assert "AMAP_API_KEY" not in internal.text
        assert "LLM_API_KEY" not in internal.text
        assert "WEB_FETCH_API_KEY" not in internal.text
        assert "WEB_SEARCH_API_KEY" not in internal.text

        identity = client.post("/api/chat/identity")
        assert identity.status_code == 200
        chat = client.post("/api/chat", json={"message": "上海有哪些机厅"})
        assert chat.status_code == 200
        assert all(marker in chat.json()["reply"] for marker in _GUIDANCE_MARKERS)
