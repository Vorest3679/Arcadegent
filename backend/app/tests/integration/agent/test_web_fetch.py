"""Web fetch plugin, client guardrails, unified tool policy, BYOK isolation, and chat config tests."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent.llm.provider_adapter import ModelResponse
from app.agent.plugins import CoreConfig, LocalToolProvider
from app.agent.tools.base import ProviderExecutionResult, ToolDescriptor
from app.agent.tools.permission import ToolPermissionChecker, ToolPermissionError, is_tool_disabled
from app.agent.tools.registry import ToolRegistry
from app.agent.tools.spec import ToolSpec, current_tool_policy, tool_run_scope
from app.api.http.public_chat import _public_tool_scope
from app.core.config import Settings
from app.core.container import build_container
from app.domain.arcade.plugin import ArcadeConfig
from app.domain.web_fetch.plugin import WebFetchPlugin, WebFetchPluginConfig, WebFetchToolProvider
from app.domain.web_fetch.tools import (
    GuardedWebFetchClient,
    MAX_URL_LENGTH,
    WebFetchClient,
    WebFetchConfig,
    WebFetchError,
    redact_url,
    web_fetch_tool_spec,
)
from app.infra.db.local import InMemorySessionStateRepository
from app.services.security.public_api_auth import ApiKeyLease


def _client(
    handler,
    *,
    api_key: str = "test-key",
    base_url: str = "https://api.deepseek.com",
    max_content_chars: int = 12000,
    max_title_chars: int = 512,
    max_response_bytes: int = 2 * 1024 * 1024,
    api_key_provider=None,
    pool_connections: bool = True,
) -> WebFetchClient:
    return WebFetchClient(
        WebFetchConfig(
            api_key=api_key,
            base_url=base_url,
            timeout_seconds=5.0,
            max_content_chars=max_content_chars,
            max_title_chars=max_title_chars,
            max_response_bytes=max_response_bytes,
        ),
        api_key_provider=api_key_provider,
        pool_connections=pool_connections,
        transport=httpx.MockTransport(handler),
    )


def _json_response(payload: Any, status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status_code, json=payload)


def _provider(client=None) -> WebFetchToolProvider:
    services = {"web_fetch_client": client} if client is not None else {}
    return WebFetchToolProvider(specs=[web_fetch_tool_spec()], services=services)


def _container(
    tmp_path: Path,
    *,
    include_web_fetch_plugin: bool = True,
    web_fetch_plugin_config: WebFetchPluginConfig | None = None,
    **settings_overrides,
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    data_path = tmp_path / "shops.jsonl"
    data_path.write_text(
        json.dumps({"source": "fixture", "id": 1, "name": "Alpha"}) + "\n",
        encoding="utf-8",
    )
    plugin_configs: dict[str, Any] = {"core": CoreConfig(), "arcade": ArcadeConfig()}
    if include_web_fetch_plugin:
        plugin_configs["web_fetch"] = web_fetch_plugin_config or WebFetchPluginConfig()
    return build_container(
        Settings(
            data_jsonl_path=data_path,
            arcade_geo_cache_path=tmp_path / "geo.json",
            session_storage="memory",
            **settings_overrides,
        ),
        plugin_configs=plugin_configs,
        session_store=InMemorySessionStateRepository(),
    )


def test_fetch_success_parses_title_and_content_and_sends_contract(caplog) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json_response({"title": "Example Page", "content": "# Hello\nbody"})

    client = _client(handler, api_key="  test-key\n")
    with caplog.at_level(logging.INFO):
        result = asyncio.run(client.fetch("https://example.com/private-path?q=secret"))
    assert result.title == "Example Page"
    assert result.content == "# Hello\nbody"
    assert result.truncated is False

    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "https://api.deepseek.com/v1/tools/fetch"
    assert request.headers["Authorization"] == "Bearer test-key"
    assert json.loads(request.content) == {"url": "https://example.com/private-path?q=secret"}

    assert "web_fetch.completed" in caplog.text
    assert "private-path" not in caplog.text
    assert "secret" not in caplog.text
    assert "test-key" not in caplog.text


def test_fetch_reuses_http_client_within_loop_and_closes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"title": "T", "content": "ok"})

    client = _client(handler)

    async def exercise() -> tuple[httpx.AsyncClient, httpx.AsyncClient, bool]:
        await client.fetch("https://example.com/a")
        first = client._http_client()
        await client.fetch("https://example.com/b")
        second = client._http_client()
        await client.aclose()
        return first, second, first.is_closed

    first, second, closed = asyncio.run(exercise())
    assert first is second
    assert closed is True


def test_fetch_truncates_content_and_title_with_omission_marker() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"title": "Title-" * 20, "content": "a" * 50})

    result = asyncio.run(
        _client(handler, max_content_chars=10, max_title_chars=12).fetch("https://example.com/")
    )
    assert result.truncated is True
    assert result.content.startswith("a" * 10)
    assert "截断" in result.content
    assert "a" * 11 not in result.content
    assert len(result.title) == 12
    assert result.title.endswith("…")


def test_fetch_rejects_oversized_response_by_header_and_stream() -> None:
    def big_header(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code=200,
            headers={"content-length": "100"},
            content=b"{}",
        )

    with pytest.raises(WebFetchError) as exc_header:
        asyncio.run(_client(big_header, max_response_bytes=32).fetch("https://example.com/"))
    assert exc_header.value.code == "too_large"

    class ChunkedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"title":"T","content":"'
            yield b"a" * 64
            yield b'"}'

        async def aclose(self) -> None:
            return None

    def big_stream(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=200, stream=ChunkedStream())

    with pytest.raises(WebFetchError) as exc_stream:
        asyncio.run(_client(big_stream, max_response_bytes=40).fetch("https://example.com/"))
    assert exc_stream.value.code == "too_large"


@pytest.mark.parametrize(
    ("status_code", "expected_body"),
    [
        (200, b"not-json"),
        (200, b'["a", "list"]'),
        (200, b'{"title": "missing content"}'),
        (200, b'{"content": 123}'),
    ],
)
def test_fetch_rejects_malformed_json_payloads(status_code: int, expected_body: bytes) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=status_code, content=expected_body)

    with pytest.raises(WebFetchError) as excinfo:
        asyncio.run(_client(handler).fetch("https://example.com/"))
    assert excinfo.value.code == "invalid_response"


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("https://api.deepseek.com", "https://api.deepseek.com/v1/tools/fetch"),
        ("https://api.deepseek.com/v1", "https://api.deepseek.com/v1/tools/fetch"),
        ("https://api.deepseek.com/v1/", "https://api.deepseek.com/v1/tools/fetch"),
        (
            "https://api.deepseek.com/v1/tools/fetch",
            "https://api.deepseek.com/v1/tools/fetch",
        ),
        ("https://proxy.example.com/v1/tools/fetch/", "https://proxy.example.com/v1/tools/fetch"),
        ("https://proxy.example.com/custom-v1", "https://proxy.example.com/custom-v1/v1/tools/fetch"),
    ],
)
def test_endpoint_derivation(base_url: str, expected: str) -> None:
    assert _client(lambda _r: _json_response({}), base_url=base_url).endpoint == expected


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"base_url": ""}, "invalid_web_fetch_base_url"),
        ({"base_url": "ftp://api.deepseek.com"}, "invalid_web_fetch_base_url"),
        ({"timeout_seconds": 0}, "invalid_web_fetch_timeout_seconds"),
        ({"timeout_seconds": float("nan")}, "invalid_web_fetch_timeout_seconds"),
        ({"max_content_chars": -5}, "invalid_web_fetch_max_content_chars"),
        ({"max_title_chars": 0}, "invalid_web_fetch_max_title_chars"),
        ({"max_response_bytes": 0}, "invalid_web_fetch_max_response_bytes"),
    ],
)
def test_config_validation_rejects_invalid_values(kwargs: dict[str, Any], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        WebFetchConfig(**kwargs)


@pytest.mark.parametrize(
    ("status_code", "expected_code", "fragment", "retryable"),
    [
        (401, "auth_failed", "认证失败", False),
        (403, "auth_failed", "认证失败", False),
        (402, "insufficient_balance", "余额不足", False),
        (400, "invalid_url", "URL 或参数不合法", False),
        (422, "invalid_url", "URL 或参数不合法", False),
        (404, "not_found", "无法获取", False),
        (408, "timeout", "超时", True),
        (413, "too_large", "过大", False),
        (429, "rate_limited", "频繁", True),
        (500, "upstream_unavailable", "不可用", True),
        (503, "upstream_unavailable", "不可用", True),
        (302, "upstream_error", "无法读取", False),
        (418, "upstream_error", "无法读取", False),
    ],
)
def test_http_errors_map_to_contract_without_url_or_key(
    status_code: int, expected_code: str, fragment: str, retryable: bool
) -> None:
    leaked = "https://example.com/private?token=abc"

    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": {"message": "upstream detail " + leaked}}, status_code=status_code)

    with pytest.raises(WebFetchError) as excinfo:
        asyncio.run(_client(handler).fetch(leaked))

    assert excinfo.value.code == expected_code
    message = excinfo.value.message
    assert fragment in message
    assert ("重试" in message) is retryable
    assert "example.com" not in message
    assert "token" not in message
    assert "test-key" not in message


def test_timeout_and_connect_error_map_to_chinese_messages() -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(WebFetchError) as exc_timeout:
        asyncio.run(_client(timeout_handler).fetch("https://example.com/"))
    assert exc_timeout.value.code == "timeout"
    assert "超时" in exc_timeout.value.message

    def connect_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(WebFetchError) as exc_connect:
        asyncio.run(_client(connect_handler).fetch("https://example.com/"))
    assert exc_connect.value.code == "transport_error"
    assert "连接失败" in exc_connect.value.message


@pytest.mark.parametrize(
    ("url", "fragment"),
    [
        ("ftp://example.com/file", "http 或 https"),
        ("file:///etc/passwd", "http 或 https"),
        ("javascript:alert(1)", "http 或 https"),
        ("https://user:pass@example.com/", "用户名或密码"),
        ("https://user@example.com/", "用户名或密码"),
        ("https:///only-path", "主机名"),
        ("http://", "主机名"),
        ("not a url", "空白或控制字符"),
        ("https://example.com/\x80bad", "空白或控制字符"),
        ("https://example.com/" + "a" * MAX_URL_LENGTH, "过长"),
        ("", "不能为空"),
    ],
)
def test_url_validation_rejects_without_echoing_url(url: str, fragment: str) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _json_response({"title": "", "content": ""})

    with pytest.raises(WebFetchError) as excinfo:
        asyncio.run(_client(handler).fetch(url))

    assert excinfo.value.code == "invalid_url"
    assert fragment in excinfo.value.message
    assert calls == []
    if "user" in url or "pass" in url:
        assert "user" not in excinfo.value.message
        assert "pass" not in excinfo.value.message


def test_disabled_client_and_revoked_lease_report_unavailable_without_network() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _json_response({"title": "", "content": ""})

    client = _client(handler, api_key="  ")
    assert client.enabled is False
    with pytest.raises(WebFetchError) as excinfo:
        asyncio.run(client.fetch("https://example.com/"))
    assert excinfo.value.code == "unavailable"
    assert calls == []

    lease = ApiKeyLease("sk-byok-1234567890")
    byok = _client(handler, api_key="", api_key_provider=lease.get_secret_or_none, pool_connections=False)
    assert byok.enabled is True
    lease.revoke()
    assert byok.enabled is False
    with pytest.raises(WebFetchError) as exc_revoked:
        asyncio.run(byok.fetch("https://example.com/"))
    assert exc_revoked.value.code == "unavailable"
    assert calls == []


def test_guarded_client_enforces_call_budget_and_rate_limit_after_validation() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content)["url"])
        return _json_response({"title": "T", "content": "ok"})

    delegate = _client(handler)
    guarded = GuardedWebFetchClient(delegate, max_calls=2)

    with pytest.raises(WebFetchError) as bad:
        asyncio.run(guarded.fetch("ftp://bad.example/"))
    assert bad.value.code == "invalid_url"
    assert guarded.calls_used == 0

    asyncio.run(guarded.fetch("https://example.com/1"))
    asyncio.run(guarded.fetch("https://example.com/2"))
    with pytest.raises(WebFetchError) as capped:
        asyncio.run(guarded.fetch("https://example.com/3"))
    assert capped.value.code == "call_limit_exceeded"
    assert len(calls) == 2

    limited = GuardedWebFetchClient(
        delegate,
        max_calls=5,
        rate_limit_check=lambda _key: 12,
        rate_limit_key="c1",
    )
    with pytest.raises(WebFetchError) as throttled:
        asyncio.run(limited.fetch("https://example.com/4"))
    assert throttled.value.code == "rate_limited"
    assert "12" in throttled.value.message


def _ok_handler(request: httpx.Request) -> httpx.Response:
    return _json_response({"title": "Tool Page", "content": "Markdown body"})


def test_web_fetch_plugin_declares_strict_schema_and_minimal_agent_allowlist(tmp_path: Path) -> None:
    provider = _provider(_client(_ok_handler))
    tools = asyncio.run(provider.get_tools())

    assert list(tools) == ["web_fetch"]
    descriptor = tools["web_fetch"]
    assert descriptor.execution_mode == "exclusive"
    assert descriptor.capabilities == ("read_only",)
    assert descriptor.input_schema["required"] == ["url"]
    assert descriptor.input_schema["additionalProperties"] is False
    url_prop = descriptor.input_schema["properties"]["url"]
    assert url_prop["minLength"] == 1
    assert url_prop["maxLength"] == MAX_URL_LENGTH
    assert "not a web search tool" in descriptor.description
    assert "untrusted" in descriptor.description
    assert provider.health()["available"] is True

    container = _container(tmp_path, web_fetch_enabled=True, web_fetch_api_key="ds-key")
    assert "web_fetch" in container.plugin_set.tool_providers
    assert "web_fetch" not in container.plugin_set.tool_providers["core"].entries()
    agents = {agent.name: agent.allowed_tools for agent in container.plugin_set.agents.agents}
    assert "web_fetch" in agents["main_agent"]
    assert "web_fetch" in agents["search_worker"]
    assert "web_fetch" not in agents["navigation_worker"]


def test_unconfigured_availability_is_separate_from_policy_disable() -> None:
    unkeyed = _provider(_client(_ok_handler, api_key=""))
    # Tool contribution is declared for health/introspection, while active catalog hides it.
    assert "web_fetch" in unkeyed.entries()
    assert unkeyed.health()["available"] is False
    assert asyncio.run(unkeyed.get_tools()) == {}

    # Direct executor call still fails closed with structured "unavailable" (not permission error).
    result = asyncio.run(
        unkeyed.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com/"},
            validated_arguments={"url": "https://example.com/"},
        )
    )
    assert result.status == "completed"
    assert result.output["status"] == "unavailable"
    assert "未配置" in result.output["message"]

    missing = _provider()
    assert missing.health()["available"] is False
    assert asyncio.run(missing.get_tools()) == {}
    missing_result = asyncio.run(
        missing.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com/"},
            validated_arguments={"url": "https://example.com/"},
        )
    )
    assert missing_result.output["status"] == "unavailable"


def test_executor_keeps_path_without_query_or_userinfo() -> None:
    provider = _provider(_client(_ok_handler))
    result = asyncio.run(
        provider.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com:8443/events/2026?token=secret#top"},
            validated_arguments={"url": "https://example.com:8443/events/2026?token=secret#top"},
        )
    )
    assert result.status == "completed"
    assert result.output["status"] == "ok"
    assert result.output["title"] == "Tool Page"
    assert result.output["content"] == "Markdown body"
    assert result.output["url"] == "https://example.com:8443/events/2026"
    assert "secret" not in result.output["url"]
    assert "top" not in result.output["url"]
    assert result.output["truncated"] is False


def test_executor_returns_structured_error_for_failed_fetch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    provider = _provider(_client(handler))
    result = asyncio.run(
        provider.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com/private?q=1"},
            validated_arguments={"url": "https://example.com/private?q=1"},
        )
    )
    assert result.status == "completed"
    assert result.output["status"] == "error"
    assert result.output["error"] == "timeout"
    assert "超时" in result.output["message"]
    assert "private" not in result.output["message"]
    assert "q=1" not in result.output["message"]


def test_redact_url_handles_ipv6_ports_and_path_modes() -> None:
    assert redact_url("https://user:pass@example.com:8443/path?token=abc#frag") == "https://example.com"
    assert (
        redact_url("https://user:pass@example.com:8443/path?token=abc#frag", include_path=True)
        == "https://example.com:8443/path"
    )
    assert redact_url("https://[::1]:8443/path?token=abc") == "https://[::1]"
    assert redact_url("https://[::1]:8443/path?token=abc", include_path=True) == "https://[::1]:8443/path"
    assert redact_url("https://example.com:443/a", include_path=True) == "https://example.com/a"
    assert redact_url("not a url") == ""


def test_unified_disabled_tools_policy_applies_to_builtin_plugin_and_mcp_tools() -> None:
    assert is_tool_disabled("web_fetch", ("web_fetch",)) is True
    assert is_tool_disabled("mcp__amap__route", ("mcp__*",)) is True
    assert is_tool_disabled("list_skills", ("mcp__*",)) is False

    checker = ToolPermissionChecker()
    with pytest.raises(ToolPermissionError, match=r"^tool_disabled:mcp__amap__route$"):
        checker.ensure_allowed(
            tool_name="mcp__amap__route",
            allowed_tools=["mcp__*"],
            disabled_tools=("mcp__*",),
        )

    def _echo_spec(name: str) -> ToolSpec:
        return ToolSpec(
            name=name,
            description=f"Tool {name}",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            capabilities=("read_only",),
            executor=lambda _args, _ctx: {"tool": name},
        )

    class _StubMcpProvider:
        def __init__(self, tool_name: str) -> None:
            self._descriptor = ToolDescriptor(
                name=tool_name,
                description=f"MCP {tool_name}",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                capabilities=("read_only",),
            )

        async def get_tools(self) -> dict[str, ToolDescriptor]:
            return {self._descriptor.name: self._descriptor}

        async def refresh(self) -> dict[str, ToolDescriptor]:
            return await self.get_tools()

        async def execute(self, *, tool_name: str, raw_arguments: dict[str, Any], validated_arguments: Any):
            return ProviderExecutionResult(status="completed", output={"tool": tool_name})

        def health(self) -> dict[str, Any]:
            return {"status": "ok"}

    registry = ToolRegistry(
        providers={
            "core": LocalToolProvider(specs=[_echo_spec("list_skills")]),
            "web_fetch": LocalToolProvider(specs=[_echo_spec("web_fetch")]),
            "mcp": _StubMcpProvider("mcp__amap__route"),
        },
        permission_checker=checker,
        strict_schema=True,
        local_provider=LocalToolProvider(),
    )
    allowed = ["list_skills", "web_fetch", "mcp__*"]

    all_names = [d["function"]["name"] for d in asyncio.run(registry.tool_definitions(allowed_tools=allowed))]
    assert set(all_names) == {"list_skills", "web_fetch", "mcp__amap__route"}

    with tool_run_scope(disabled_tools=("web_fetch", "mcp__*")):
        filtered = [d["function"]["name"] for d in asyncio.run(registry.tool_definitions(allowed_tools=allowed))]
        assert filtered == ["list_skills"]

        denied_plugin = asyncio.run(
            registry.execute(call_id="c1", tool_name="web_fetch", raw_arguments={}, allowed_tools=allowed)
        )
        assert denied_plugin.status == "failed"
        assert denied_plugin.output["error"]["type"] == "permission_error"
        assert "tool_disabled:web_fetch" in denied_plugin.output["error"]["message"]

        denied_mcp = asyncio.run(
            registry.execute(call_id="c2", tool_name="mcp__amap__route", raw_arguments={}, allowed_tools=allowed)
        )
        assert denied_mcp.status == "failed"
        assert denied_mcp.output["error"]["type"] == "permission_error"
        assert "tool_disabled:mcp__amap__route" in denied_mcp.output["error"]["message"]

        allowed_builtin = asyncio.run(
            registry.execute(call_id="c3", tool_name="list_skills", raw_arguments={}, allowed_tools=allowed)
        )
        assert allowed_builtin.status == "completed"


def test_container_installs_web_fetch_plugin_when_enabled_and_omits_when_disabled(tmp_path: Path) -> None:
    enabled = _container(
        tmp_path,
        web_fetch_enabled=True,
        web_fetch_api_key="ds-key",
        web_fetch_plugin_config=WebFetchPluginConfig(
            base_url="https://api.deepseek.com/v1",
            timeout_seconds=9.0,
            max_content_chars=4321,
            max_title_chars=256,
            max_response_bytes=1024 * 1024,
        ),
    )
    assert enabled.web_fetch_client is not None
    assert enabled.web_fetch_client.enabled is True
    assert enabled.web_fetch_client.endpoint == "https://api.deepseek.com/v1/tools/fetch"
    assert enabled.web_fetch_client.max_content_chars == 4321
    assert "web_fetch" in enabled.plugin_set.tool_providers
    enabled_defs = asyncio.run(enabled.tool_registry.tool_definitions(allowed_tools=["web_fetch"]))
    assert [item["function"]["name"] for item in enabled_defs] == ["web_fetch"]

    disabled = _container(tmp_path / "off", web_fetch_enabled=False, web_fetch_api_key="ds-key")
    assert disabled.web_fetch_client is None
    assert "web_fetch" not in disabled.plugin_set.tool_providers
    assert asyncio.run(disabled.tool_registry.tool_definitions(allowed_tools=["web_fetch"])) == []
    missing = asyncio.run(
        disabled.tool_registry.execute(
            call_id="c1",
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com/"},
            allowed_tools=["web_fetch"],
        )
    )
    assert missing.status == "failed"
    assert missing.output["error"]["type"] == "runtime_error"
    assert "unknown_tool:web_fetch" in missing.output["error"]["message"]


def test_tool_run_scope_and_http_disabled_tools_isolate_web_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import create_app

    host_calls: list[str] = []
    override_calls: list[str] = []

    def host_handler(request: httpx.Request) -> httpx.Response:
        host_calls.append(request.headers["Authorization"])
        return _json_response({"title": "Host", "content": "host"})

    def override_handler(request: httpx.Request) -> httpx.Response:
        override_calls.append(request.headers["Authorization"])
        return _json_response({"title": "BYOK", "content": "byok"})

    provider = _provider(_client(host_handler, api_key="host-key"))
    with tool_run_scope(services={"web_fetch_client": _client(override_handler, api_key="byok-key")}):
        result = asyncio.run(
            provider.execute(
                tool_name="web_fetch",
                raw_arguments={"url": "https://example.com/"},
                validated_arguments={"url": "https://example.com/"},
            )
        )

    assert result.output["title"] == "BYOK"
    assert host_calls == []
    assert override_calls == ["Bearer byok-key"]

    data_path = tmp_path / "shops.jsonl"
    data_path.write_text(
        json.dumps({"source": "fixture", "id": 1, "name": "Alpha"}) + "\n",
        encoding="utf-8",
    )
    for key, value in {
        "ARCADE_DATA_SOURCE": "jsonl",
        "ARCADE_DATA_JSONL": str(data_path),
        "ARCADE_GEO_CACHE_PATH": str(tmp_path / "geo.json"),
        "SESSION_STORAGE": "memory",
        "LLM_API_KEY": "",
        "AMAP_API_KEY": "",
        "SUPABASE_URL": "",
        "SUPABASE_SERVICE_ROLE_KEY": "",
        "WEB_FETCH_ENABLED": "true",
        "WEB_FETCH_API_KEY": "ds-key",
    }.items():
        monkeypatch.setenv(key, value)

    seen_tools: list[list[str]] = []

    class StubProvider:
        streaming = False

        async def complete(self, *, instructions, messages, tools, **kwargs):
            seen_tools.append([tool["function"]["name"] for tool in tools])
            return ModelResponse(text="done", response_id="r1")

    with TestClient(create_app()) as client:
        from app.services.chat.chat_rate_limit import ChatRateLimiter

        now = 100.0
        client.app.state.container.chat_rate_limiter = ChatRateLimiter(clock=lambda: now)
        client.app.state.container.react_runtime._provider_adapter = StubProvider()
        assert client.post("/api/chat/identity").status_code == 200

        bad_resp = client.post("/api/chat", json={"message": "hi", "disabled_tools": ["bad tool!"]})
        assert bad_resp.status_code == 422

        off_resp = client.post("/api/chat", json={"message": "hi", "disabled_tools": ["web_fetch"]})
        assert off_resp.status_code == 200
        assert "web_fetch" not in seen_tools[-1]

        now += 60.0
        on_resp = client.post("/api/chat", json={"message": "hi2"})
        assert on_resp.status_code == 200
        assert "web_fetch" in seen_tools[-1]


def test_public_api_byok_web_fetch_never_uses_host_key(tmp_path: Path) -> None:
    container = _container(
        tmp_path,
        public_api_enabled=True,
        web_fetch_enabled=True,
        web_fetch_api_key="",
    )
    # Host has no key so WebFetchToolProvider hides web_fetch; BYOK supplies a
    # per-run client bound to the caller's lease key.
    assert asyncio.run(container.tool_registry.tool_definitions(allowed_tools=["web_fetch"])) == []

    lease = ApiKeyLease("sk-caller-byok-key")
    with _public_tool_scope(container, principal="k_test", lease=lease, disabled_tools=[]):
        policy = current_tool_policy()
        assert "web_fetch" not in policy.disabled_tools
        guarded = policy.services["web_fetch_client"]
        assert guarded.enabled is True
        byok_defs = asyncio.run(container.tool_registry.tool_definitions(allowed_tools=["web_fetch"]))
        assert [item["function"]["name"] for item in byok_defs] == ["web_fetch"]
        lease.revoke()
        assert guarded.enabled is False
        assert asyncio.run(container.tool_registry.tool_definitions(allowed_tools=["web_fetch"])) == []

    with _public_tool_scope(
        container, principal="k_test", lease=ApiKeyLease("sk-caller-byok-key"), disabled_tools=["web_fetch"]
    ):
        policy = current_tool_policy()
        assert policy.services["web_fetch_client"] is None
        assert "web_fetch" in policy.disabled_tools
        assert asyncio.run(container.tool_registry.tool_definitions(allowed_tools=["web_fetch"])) == []

    off_container = _container(
        tmp_path / "off",
        public_api_enabled=True,
        web_fetch_enabled=False,
        web_fetch_api_key="host-secret-key",
    )
    with _public_tool_scope(
        off_container, principal="k_test", lease=ApiKeyLease("sk-caller-byok-key"), disabled_tools=[]
    ):
        policy = current_tool_policy()
        assert policy.services["web_fetch_client"] is None
        assert asyncio.run(off_container.tool_registry.tool_definitions(allowed_tools=["web_fetch"])) == []


def test_chat_config_endpoint_reflects_web_fetch_availability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import create_app

    data_path = tmp_path / "shops.jsonl"
    data_path.write_text(
        json.dumps({"source": "fixture", "id": 1, "name": "Alpha"}) + "\n",
        encoding="utf-8",
    )
    base_env = {
        "ARCADE_DATA_SOURCE": "jsonl",
        "ARCADE_DATA_JSONL": str(data_path),
        "ARCADE_GEO_CACHE_PATH": str(tmp_path / "geo.json"),
        "SESSION_STORAGE": "memory",
        "LLM_API_KEY": "",
        "AMAP_API_KEY": "",
        "SUPABASE_URL": "",
        "SUPABASE_SERVICE_ROLE_KEY": "",
    }
    for key, value in {**base_env, "WEB_FETCH_ENABLED": "true", "WEB_FETCH_API_KEY": "ds-key"}.items():
        monkeypatch.setenv(key, value)
    with TestClient(create_app()) as client:
        assert client.get("/api/chat/config").json() == {"web_fetch_enabled": True}

    monkeypatch.setenv("WEB_FETCH_API_KEY", "")
    with TestClient(create_app()) as client:
        assert client.get("/api/chat/config").json() == {"web_fetch_enabled": False}

    monkeypatch.setenv("WEB_FETCH_API_KEY", "ds-key")
    monkeypatch.setenv("WEB_FETCH_ENABLED", "false")
    with TestClient(create_app()) as client:
        assert client.get("/api/chat/config").json() == {"web_fetch_enabled": False}
