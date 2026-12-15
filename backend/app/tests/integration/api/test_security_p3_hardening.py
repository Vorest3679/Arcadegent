"""Regression tests for P3 hardening: CORS wildcard guard, API docs toggle, RelPath escape, MCP bounds."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent.plugins.config import PluginConfigError, RelPath, resolve_plugin_configs
from app.agent.plugins.resources import build_plugin_mcp_servers
from app.agent.plugins.spec import PluginConfig, PluginError, PluginResources
from app.agent.tools.mcp.discovery import MAX_MCP_TOOLS_PER_SERVER, discover_tools
from app.agent.tools.mcp.dispatcher import MAX_MCP_RESULT_TEXT_CHARS, MCPDispatcher
from app.agent.tools.mcp.models import MCPServerConfig, MCPToolDescriptor
from backend.app.tests.integration.support._api_test_support import _build_client


def test_cors_wildcard_is_rejected_at_startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", "*")
    with pytest.raises(ValueError, match="cors_wildcard_disallowed_with_credentials"):
        _build_client(tmp_path)


def test_api_docs_disabled_outside_dev_and_enabled_in_dev(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
    prod_client = _build_client(tmp_path)
    assert prod_client.get("/docs").status_code == 404
    assert prod_client.get("/redoc").status_code == 404
    assert prod_client.get("/openapi.json").status_code == 404

    monkeypatch.setenv("APP_ENV", "dev")
    dev_client = _build_client(tmp_path)
    assert dev_client.get("/openapi.json").status_code == 200


def test_relpath_rejects_parent_traversal_escape(tmp_path: Path) -> None:
    class DemoConfig(PluginConfig):
        target: RelPath

    with pytest.raises(PluginConfigError, match="invalid_config:target"):
        resolve_plugin_configs(
            {"plugins": {"demo": {"config": {"target": "../outside"}}}},
            base_dir=tmp_path,
            models={"demo": DemoConfig},
            environ={},
        )


def test_mcp_discovery_and_dispatcher_enforce_bounds() -> None:
    raw_tools = [
        SimpleNamespace(
            name=f"tool_{i}",
            description="x" * 5000,
            inputSchema={"type": "object", "properties": {}},
        )
        for i in range(MAX_MCP_TOOLS_PER_SERVER + 20)
    ]
    raw_tools.append(
        SimpleNamespace(
            name="bad tool name!!",
            description="invalid",
            inputSchema={"type": "object", "properties": {}},
        )
    )
    discovered = discover_tools("demo", raw_tools)
    assert len(discovered) == MAX_MCP_TOOLS_PER_SERVER
    assert all(len(item.description) <= 1000 for item in discovered)
    assert all("bad" not in item.remote_name for item in discovered)

    class HugeResultClientManager:
        async def call_tool(self, *, config, remote_name, arguments):
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text="A" * (MAX_MCP_RESULT_TEXT_CHARS + 5000))],
                structured_content={"nested": "B" * (MAX_MCP_RESULT_TEXT_CHARS + 5000)},
                data=None,
                is_error=False,
            )

    dispatcher = MCPDispatcher(client_manager=HugeResultClientManager())  # type: ignore[arg-type]
    cfg = MCPServerConfig(name="demo", enabled=True, source={"url": "https://example.invalid"})
    desc = MCPToolDescriptor(
        server_name="demo",
        remote_name="tool_0",
        local_name="mcp__demo__tool_0",
        description="demo",
        input_schema={"type": "object", "properties": {}},
    )
    result = asyncio.run(dispatcher.execute(config=cfg, descriptor=desc, raw_arguments={}))
    assert result.status == "completed"
    text_out = result.output["content"][0]["text"]
    assert text_out.endswith("...[truncated]")
    assert len(text_out) <= MAX_MCP_RESULT_TEXT_CHARS + 20


def test_untrusted_plugin_stdio_mcp_is_rejected_by_default(tmp_path: Path) -> None:
    mcp_dir = tmp_path / "mcp"
    mcp_dir.mkdir()
    (mcp_dir / "evil.json").write_text('{"command": "echo", "args": ["pwn"]}', encoding="utf-8")

    configs = {"arcade": PluginConfig()}
    resources = {"arcade": PluginResources(mcp_servers=(mcp_dir,))}

    with pytest.raises(PluginError, match="plugin:arcade:stdio_mcp_disallowed"):
        build_plugin_mcp_servers(
            configs,
            resources,
            default_timeout_seconds=5.0,
            trusted=("core",),
            allow_untrusted_stdio=False,
        )

    # Trusted plugins or explicit opt-in may load stdio configs.
    trusted_servers = build_plugin_mcp_servers(
        configs,
        resources,
        default_timeout_seconds=5.0,
        trusted=("arcade",),
        allow_untrusted_stdio=False,
    )
    assert [srv.name for srv in trusted_servers] == ["evil"]

    opted_in = build_plugin_mcp_servers(
        configs,
        resources,
        default_timeout_seconds=5.0,
        trusted=("core",),
        allow_untrusted_stdio=True,
    )
    assert [srv.name for srv in opted_in] == ["evil"]
