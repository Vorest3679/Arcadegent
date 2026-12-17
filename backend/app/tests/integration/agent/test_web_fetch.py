"""DeepSeek web fetch client and the manifest-registered ``web_fetch`` tool."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.agent.tools.builtin import BuiltinToolProvider
from app.agent.plugins import CoreConfig
from app.agent.tools.builtin.web_fetch_client import (
    MAX_URL_LENGTH,
    WebFetchClient,
    WebFetchConfig,
    WebFetchError,
    redact_url,
)


def _client(
    handler,
    *,
    api_key: str = "test-key",
    base_url: str = "https://api.deepseek.com",
    max_content_chars: int = 12000,
) -> WebFetchClient:
    return WebFetchClient(
        WebFetchConfig(
            api_key=api_key,
            base_url=base_url,
            timeout_seconds=5.0,
            max_content_chars=max_content_chars,
        ),
        transport=httpx.MockTransport(handler),
    )


def _json_response(payload: dict, status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status_code, json=payload)


def test_fetch_success_parses_title_and_content_and_sends_contract() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json_response({"title": "Example Page", "content": "# Hello\nbody"})

    result = asyncio.run(_client(handler).fetch("https://example.com/page?q=secret"))
    assert result.title == "Example Page"
    assert result.content == "# Hello\nbody"
    assert result.truncated is False

    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "https://api.deepseek.com/v1/tools/fetch"
    assert request.headers["Authorization"] == "Bearer test-key"
    assert json.loads(request.content) == {"url": "https://example.com/page?q=secret"}


def test_fetch_truncates_content_with_omission_marker() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"title": "T", "content": "a" * 50})

    result = asyncio.run(_client(handler, max_content_chars=10).fetch("https://example.com/"))
    assert result.truncated is True
    assert result.content.startswith("a" * 10)
    assert "截断" in result.content
    assert "a" * 11 not in result.content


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
    ],
)
def test_endpoint_derivation(base_url: str, expected: str) -> None:
    assert _client(lambda _r: _json_response({}), base_url=base_url).endpoint == expected


@pytest.mark.parametrize(
    ("status_code", "fragment"),
    [
        (401, "认证失败"),
        (403, "认证失败"),
        (400, "URL 不合法"),
        (404, "无法获取"),
        (413, "过大"),
        (429, "频繁"),
        (500, "不可用"),
        (503, "不可用"),
    ],
)
def test_http_errors_map_to_chinese_messages_without_url_or_key(
    status_code: int, fragment: str
) -> None:
    leaked = "https://example.com/private?token=abc"

    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": {"message": "upstream detail " + leaked}}, status_code=status_code)

    with pytest.raises(WebFetchError) as excinfo:
        asyncio.run(_client(handler).fetch(leaked))

    message = excinfo.value.message
    assert fragment in message
    assert "example.com" not in message
    assert "token" not in message
    assert "test-key" not in message


def test_timeout_maps_to_chinese_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(WebFetchError) as excinfo:
        asyncio.run(_client(handler).fetch("https://example.com/"))

    assert excinfo.value.code == "timeout"
    assert "超时" in excinfo.value.message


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


def test_disabled_client_reports_unavailable_without_network() -> None:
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


def test_web_fetch_is_registered_in_the_manifest() -> None:
    provider = BuiltinToolProvider()
    tools = asyncio.run(provider.get_tools())

    assert "web_fetch" in tools
    descriptor = tools["web_fetch"]
    assert descriptor.execution_mode == "exclusive"
    assert {"builtin", "read_only"} <= set(descriptor.capabilities)
    assert descriptor.input_schema["required"] == ["url"]
    assert descriptor.input_schema["additionalProperties"] is False
    assert list(descriptor.input_schema["properties"]) == ["url"]
    assert provider.health()["tool_files"]["web_fetch"] == "web_fetch.json"


def _ok_handler(request: httpx.Request) -> httpx.Response:
    return _json_response({"title": "Tool Page", "content": "Markdown body"})


def test_executor_reads_the_injected_client_through_tool_context() -> None:
    client = _client(_ok_handler)
    provider = BuiltinToolProvider(services={"web_fetch_client": client})
    result = asyncio.run(
        provider.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com/path"},
            validated_arguments={"url": "https://example.com/path"},
        )
    )
    assert result.status == "completed"
    assert result.output["status"] == "ok"
    assert result.output["title"] == "Tool Page"
    assert result.output["content"] == "Markdown body"
    assert result.output["url"] == "https://example.com"
    assert "path" not in result.output["url"]
    assert result.output["truncated"] is False


def test_executor_reports_unavailable_when_client_is_missing_or_disabled() -> None:
    disabled = BuiltinToolProvider(services={"web_fetch_client": _client(_ok_handler, api_key="")})
    result = asyncio.run(
        disabled.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com/"},
            validated_arguments={"url": "https://example.com/"},
        )
    )
    assert result.status == "completed"
    assert result.output["status"] == "unavailable"
    assert "未配置" in result.output["message"]

    missing = BuiltinToolProvider()
    missing_result = asyncio.run(
        missing.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com/"},
            validated_arguments={"url": "https://example.com/"},
        )
    )
    assert missing_result.output["status"] == "unavailable"


def test_executor_returns_structured_error_for_failed_fetch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    provider = BuiltinToolProvider(services={"web_fetch_client": _client(handler)})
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


def test_redact_url_keeps_only_scheme_and_host() -> None:
    assert redact_url("https://user:pass@example.com:8443/path?token=abc#frag") == "https://example.com"
    assert redact_url("not a url") == ""


def test_container_wires_web_fetch_client_with_enable_flag(tmp_path) -> None:
    from app.core.config import Settings
    from app.core.container import build_container
    from app.domain.arcade.plugin import ArcadeConfig

    data_path = tmp_path / "shops.jsonl"
    data_path.write_text(json.dumps({"source": "fixture", "id": 1, "name": "Alpha"}) + "\n", encoding="utf-8")

    def build(**overrides):
        return build_container(
            Settings(
                data_jsonl_path=data_path,
                arcade_geo_cache_path=tmp_path / "geo.json",
                **overrides,
            ),
            plugin_configs={"core": CoreConfig(), "arcade": ArcadeConfig()},
        )

    enabled = build(
        web_fetch_enabled=True,
        web_fetch_api_key="ds-key",
        web_fetch_base_url="https://api.deepseek.com/v1",
        web_fetch_timeout_seconds=9.0,
        web_fetch_max_content_chars=4321,
    )
    assert enabled.web_fetch_client.enabled is True
    assert enabled.web_fetch_client.endpoint == "https://api.deepseek.com/v1/tools/fetch"
    assert enabled.web_fetch_client.max_content_chars == 4321
    core_provider = enabled.plugin_set.tool_providers["core"]
    assert "web_fetch_client" in core_provider.health()["services"]
    assert "web_fetch" in core_provider.entries()

    disabled = build(web_fetch_enabled=False, web_fetch_api_key="ds-key")
    assert disabled.web_fetch_client.enabled is False
    assert "web_fetch" in disabled.plugin_set.tool_providers["core"].entries()


def test_executor_uses_client_max_content_chars_truncation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"title": "T", "content": "x" * 100})

    provider = BuiltinToolProvider(
        services={"web_fetch_client": _client(handler, max_content_chars=20)}
    )
    result = asyncio.run(
        provider.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com/"},
            validated_arguments={"url": "https://example.com/"},
        )
    )
    assert result.output["status"] == "ok"
    assert result.output["truncated"] is True
    assert result.output["content"].startswith("x" * 20)
    assert "截断" in result.output["content"]
