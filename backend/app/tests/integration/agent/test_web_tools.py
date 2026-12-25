"""Web tools plugin (DeepSeek Search & Fetch), guardrails, unified tool policy, BYOK isolation, and chat config tests."""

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
from app.domain.web_tools.plugin import WebToolsPlugin, WebToolsPluginConfig, WebToolsProvider
from app.domain.web_tools.tools import (
    GuardedWebFetchClient,
    GuardedWebSearchClient,
    MAX_QUERY_LENGTH,
    MAX_URL_LENGTH,
    WebFetchClient,
    WebFetchConfig,
    WebFetchError,
    WebSearchClient,
    WebSearchConfig,
    WebSearchError,
    redact_url,
    sanitize_result_url,
    web_fetch_tool_spec,
    web_search_tool_spec,
)
from app.infra.db.local import InMemorySessionStateRepository
from app.services.security.public_api_auth import ApiKeyLease


def _fetch_client(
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


def _search_client(
    handler,
    *,
    api_key: str = "test-key",
    base_url: str = "https://api.deepseek.com",
    default_count: int = 10,
    max_count: int = 20,
    max_title_chars: int = 512,
    max_snippet_chars: int = 300,
    max_summary_chars: int = 1000,
    max_response_bytes: int = 2 * 1024 * 1024,
    api_key_provider=None,
    pool_connections: bool = True,
) -> WebSearchClient:
    return WebSearchClient(
        WebSearchConfig(
            api_key=api_key,
            base_url=base_url,
            timeout_seconds=5.0,
            default_count=default_count,
            max_count=max_count,
            max_title_chars=max_title_chars,
            max_snippet_chars=max_snippet_chars,
            max_summary_chars=max_summary_chars,
            max_response_bytes=max_response_bytes,
        ),
        api_key_provider=api_key_provider,
        pool_connections=pool_connections,
        transport=httpx.MockTransport(handler),
    )


def _json_response(payload: Any, status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status_code, json=payload)


def _provider(*, fetch_client=None, search_client=None) -> WebToolsProvider:
    services: dict[str, Any] = {}
    if fetch_client is not None:
        services["web_fetch_client"] = fetch_client
    if search_client is not None:
        services["web_search_client"] = search_client
    return WebToolsProvider(
        specs=[web_fetch_tool_spec(), web_search_tool_spec()],
        services=services,
    )


def _container(
    tmp_path: Path,
    *,
    include_web_tools_plugin: bool = True,
    web_tools_plugin_config: WebToolsPluginConfig | None = None,
    **settings_overrides,
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    data_path = tmp_path / "shops.jsonl"
    data_path.write_text(
        json.dumps({"source": "fixture", "id": 1, "name": "Alpha"}) + "\n",
        encoding="utf-8",
    )
    plugin_configs: dict[str, Any] = {"core": CoreConfig(), "arcade": ArcadeConfig()}
    if include_web_tools_plugin:
        plugin_configs["web_tools"] = web_tools_plugin_config or WebToolsPluginConfig()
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


# ---------------------------------------------------------------------------
# WebFetchClient tests
# ---------------------------------------------------------------------------


def test_fetch_success_parses_title_and_content_and_sends_contract(caplog) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json_response({"title": "Example Page", "content": "# Hello\nbody"})

    client = _fetch_client(handler, api_key="  test-key\n")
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

    client = _fetch_client(handler)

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
        _fetch_client(handler, max_content_chars=10, max_title_chars=12).fetch("https://example.com/")
    )
    assert result.truncated is True
    assert result.content.startswith("a" * 10)
    assert "截断" in result.content
    assert "a" * 11 not in result.content
    assert len(result.title) == 12
    assert result.title.endswith("…")


def test_fetch_rejects_oversized_response_by_header_and_stream() -> None:
    def big_header(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=200, headers={"content-length": "100"}, content=b"{}")

    with pytest.raises(WebFetchError) as exc_header:
        asyncio.run(_fetch_client(big_header, max_response_bytes=32).fetch("https://example.com/"))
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
        asyncio.run(_fetch_client(big_stream, max_response_bytes=40).fetch("https://example.com/"))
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
        asyncio.run(_fetch_client(handler).fetch("https://example.com/"))
    assert excinfo.value.code == "invalid_response"


@pytest.mark.parametrize(
    ("base_url", "expected_fetch", "expected_search"),
    [
        (
            "https://api.deepseek.com",
            "https://api.deepseek.com/v1/tools/fetch",
            "https://api.deepseek.com/v1/tools/search",
        ),
        (
            "https://api.deepseek.com/v1",
            "https://api.deepseek.com/v1/tools/fetch",
            "https://api.deepseek.com/v1/tools/search",
        ),
        (
            "https://api.deepseek.com/v1/",
            "https://api.deepseek.com/v1/tools/fetch",
            "https://api.deepseek.com/v1/tools/search",
        ),
        (
            "https://proxy.example.com/custom-v1",
            "https://proxy.example.com/custom-v1/v1/tools/fetch",
            "https://proxy.example.com/custom-v1/v1/tools/search",
        ),
    ],
)
def test_endpoint_derivation_for_fetch_and_search(
    base_url: str, expected_fetch: str, expected_search: str
) -> None:
    assert _fetch_client(lambda _r: _json_response({}), base_url=base_url).endpoint == expected_fetch
    assert _search_client(lambda _r: _json_response({}), base_url=base_url).endpoint == expected_search
    assert (
        _fetch_client(
            lambda _r: _json_response({}), base_url="https://proxy.example.com/v1/tools/fetch/"
        ).endpoint
        == "https://proxy.example.com/v1/tools/fetch"
    )
    assert (
        _search_client(
            lambda _r: _json_response({}), base_url="https://proxy.example.com/v1/tools/search/"
        ).endpoint
        == "https://proxy.example.com/v1/tools/search"
    )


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
def test_fetch_config_validation_rejects_invalid_values(kwargs: dict[str, Any], error: str) -> None:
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
def test_fetch_http_errors_map_to_contract_without_url_or_key(
    status_code: int, expected_code: str, fragment: str, retryable: bool
) -> None:
    leaked = "https://example.com/private?token=abc"

    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": {"message": "upstream detail " + leaked}}, status_code=status_code)

    with pytest.raises(WebFetchError) as excinfo:
        asyncio.run(_fetch_client(handler).fetch(leaked))

    assert excinfo.value.code == expected_code
    message = excinfo.value.message
    assert fragment in message
    assert ("重试" in message) is retryable
    assert "example.com" not in message
    assert "token" not in message
    assert "test-key" not in message


def test_fetch_timeout_and_connect_error_map_to_chinese_messages() -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(WebFetchError) as exc_timeout:
        asyncio.run(_fetch_client(timeout_handler).fetch("https://example.com/"))
    assert exc_timeout.value.code == "timeout"
    assert "超时" in exc_timeout.value.message

    def connect_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(WebFetchError) as exc_connect:
        asyncio.run(_fetch_client(connect_handler).fetch("https://example.com/"))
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
        asyncio.run(_fetch_client(handler).fetch(url))

    assert excinfo.value.code == "invalid_url"
    assert fragment in excinfo.value.message
    assert calls == []
    if "user" in url or "pass" in url:
        assert "user" not in excinfo.value.message
        assert "pass" not in excinfo.value.message


def test_disabled_fetch_client_and_revoked_lease_report_unavailable_without_network() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _json_response({"title": "", "content": ""})

    client = _fetch_client(handler, api_key="  ")
    assert client.enabled is False
    with pytest.raises(WebFetchError) as excinfo:
        asyncio.run(client.fetch("https://example.com/"))
    assert excinfo.value.code == "unavailable"
    assert calls == []

    lease = ApiKeyLease("sk-byok-1234567890")
    byok = _fetch_client(handler, api_key="", api_key_provider=lease.get_secret_or_none, pool_connections=False)
    assert byok.enabled is True
    lease.revoke()
    assert byok.enabled is False
    with pytest.raises(WebFetchError) as exc_revoked:
        asyncio.run(byok.fetch("https://example.com/"))
    assert exc_revoked.value.code == "unavailable"
    assert calls == []


def test_guarded_fetch_client_enforces_call_budget_and_rate_limit_after_validation() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content)["url"])
        return _json_response({"title": "T", "content": "ok"})

    delegate = _fetch_client(handler)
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


# ---------------------------------------------------------------------------
# WebSearchClient tests (DeepSeek Search API POST /v1/tools/search)
# ---------------------------------------------------------------------------


def test_search_success_sends_contract_and_sanitizes_results_and_logs(caplog) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json_response(
            {
                "results": [
                    {
                        "rerank_score": 2.4567,
                        "title": "  maimai DX 2026 更新公告  ",
                        "url": "https://user:pass@example.com/news?id=42#top",
                        "snippet": "短摘要内容",
                        "summary": "详细长摘要内容",
                        "content": "",
                    },
                    {
                        "rerank_score": 1.1,
                        "title": "Bad scheme ignored",
                        "url": "javascript:alert(1)",
                        "snippet": "x",
                        "summary": "y",
                    },
                ]
            }
        )

    client = _search_client(handler, api_key="  ds-search-key\n", default_count=5, max_count=8)
    with caplog.at_level(logging.INFO):
        result = asyncio.run(
            client.search(
                "maimai DX 新版本 site:example.com",
                count=25,  # clamped to max_count=8
                ori_question="舞萌最近有什么新版本？",
            )
        )

    assert len(seen) == 1
    req = seen[0]
    assert req.method == "POST"
    assert str(req.url) == "https://api.deepseek.com/v1/tools/search"
    assert req.headers["Authorization"] == "Bearer ds-search-key"
    assert json.loads(req.content) == {
        "query": "maimai DX 新版本 site:example.com",
        "count": 8,
        "need_content": False,
        "ori_question": "舞萌最近有什么新版本？",
    }

    assert result.query == "maimai DX 新版本 site:example.com"
    assert len(result.results) == 1
    item = result.results[0]
    assert item.title == "maimai DX 2026 更新公告"
    # Preserves query parameter for follow-up web_fetch while stripping userinfo and fragment.
    assert item.url == "https://example.com/news?id=42"
    assert item.rerank_score == 2.457
    assert item.snippet == "短摘要内容"
    assert item.summary == "详细长摘要内容"

    assert "web_search.completed" in caplog.text
    assert "ds-search-key" not in caplog.text
    assert "maimai" not in caplog.text
    assert "舞萌" not in caplog.text


def test_search_truncates_fields_and_rejects_oversized_or_malformed_responses() -> None:
    def long_handler(request: httpx.Request) -> httpx.Response:
        return _json_response(
            {
                "results": [
                    {
                        "rerank_score": 9.9,
                        "title": "T" * 30,
                        "url": "https://example.com/a",
                        "snippet": "S" * 30,
                        "summary": "M" * 40,
                    }
                ]
            }
        )

    res = asyncio.run(
        _search_client(
            long_handler,
            max_title_chars=10,
            max_snippet_chars=12,
            max_summary_chars=15,
        ).search("test")
    )
    item = res.results[0]
    assert len(item.title) == 10 and item.title.endswith("…")
    assert len(item.snippet) == 12 and item.snippet.endswith("…")
    assert len(item.summary) == 15 and item.summary.endswith("…")
    assert item.rerank_score == 3.0

    def big_header(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=200, headers={"content-length": "100"}, content=b"{}")

    with pytest.raises(WebSearchError) as exc_big:
        asyncio.run(_search_client(big_header, max_response_bytes=32).search("test"))
    assert exc_big.value.code == "too_large"

    def bad_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=200, content=b'{"results": "not-a-list"}')

    with pytest.raises(WebSearchError) as exc_bad:
        asyncio.run(_search_client(bad_json).search("test"))
    assert exc_bad.value.code == "invalid_response"


@pytest.mark.parametrize(
    ("status_code", "expected_code", "fragment", "retryable"),
    [
        (401, "auth_failed", "认证失败", False),
        (403, "auth_failed", "认证失败", False),
        (402, "insufficient_balance", "余额不足", False),
        (400, "invalid_query", "查询参数不合法", False),
        (422, "invalid_query", "查询参数不合法", False),
        (408, "timeout", "超时", True),
        (413, "too_large", "过大", False),
        (429, "rate_limited", "频繁", True),
        (500, "upstream_unavailable", "不可用", True),
        (503, "upstream_unavailable", "不可用", True),
        (302, "upstream_error", "无法完成", False),
        (418, "upstream_error", "无法完成", False),
    ],
)
def test_search_http_errors_map_without_leaking_query_or_key(
    status_code: int, expected_code: str, fragment: str, retryable: bool
) -> None:
    secret_query = "secret-search-term-xyz"

    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": {"message": secret_query}}, status_code=status_code)

    with pytest.raises(WebSearchError) as excinfo:
        asyncio.run(_search_client(handler).search(secret_query))
    assert excinfo.value.code == expected_code
    assert fragment in excinfo.value.message
    assert ("重试" in excinfo.value.message) is retryable
    assert secret_query not in excinfo.value.message
    assert "test-key" not in excinfo.value.message


@pytest.mark.parametrize(
    ("kwargs", "fragment"),
    [
        ({"query": ""}, "不能为空"),
        ({"query": "   "}, "不能为空"),
        ({"query": "a" * (MAX_QUERY_LENGTH + 1)}, "过长"),
        ({"query": "bad\x00query"}, "控制字符"),
        ({"query": "ok", "count": 0}, "范围"),
        ({"query": "ok", "count": 51}, "范围"),
        ({"query": "ok", "count": True}, "整数"),
        ({"query": "ok", "ori_question": "a" * (MAX_QUERY_LENGTH + 1)}, "过长"),
    ],
)
def test_search_input_validation_rejects_without_network(kwargs: dict[str, Any], fragment: str) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _json_response({"results": []})

    with pytest.raises(WebSearchError) as excinfo:
        asyncio.run(_search_client(handler).search(**kwargs))
    assert excinfo.value.code == "invalid_query"
    assert fragment in excinfo.value.message
    assert calls == []


def test_guarded_search_client_enforces_budget_and_rate_limit_after_validation() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content)["query"])
        return _json_response({"results": []})

    delegate = _search_client(handler)
    guarded = GuardedWebSearchClient(delegate, max_calls=2)

    with pytest.raises(WebSearchError) as bad:
        asyncio.run(guarded.search("   "))
    assert bad.value.code == "invalid_query"
    assert guarded.calls_used == 0

    asyncio.run(guarded.search("q1"))
    asyncio.run(guarded.search("q2"))
    with pytest.raises(WebSearchError) as capped:
        asyncio.run(guarded.search("q3"))
    assert capped.value.code == "call_limit_exceeded"
    assert len(calls) == 2

    limited = GuardedWebSearchClient(
        delegate,
        max_calls=5,
        rate_limit_check=lambda _key: 9,
        rate_limit_key="c1",
    )
    with pytest.raises(WebSearchError) as throttled:
        asyncio.run(limited.search("q4"))
    assert throttled.value.code == "rate_limited"
    assert "9" in throttled.value.message


# ---------------------------------------------------------------------------
# Plugin, Provider, Tool Executors, and Unified Policy tests
# ---------------------------------------------------------------------------


def _ok_fetch_handler(request: httpx.Request) -> httpx.Response:
    return _json_response({"title": "Tool Page", "content": "Markdown body"})


def _ok_search_handler(request: httpx.Request) -> httpx.Response:
    return _json_response(
        {
            "results": [
                {
                    "rerank_score": 2.2,
                    "title": "Result A",
                    "url": "https://example.com/a?p=1",
                    "snippet": "short",
                    "summary": "long summary",
                }
            ]
        }
    )


def test_web_tools_plugin_declares_strict_schemas_and_minimal_agent_allowlist(tmp_path: Path) -> None:
    provider = _provider(
        fetch_client=_fetch_client(_ok_fetch_handler),
        search_client=_search_client(_ok_search_handler),
    )
    tools = asyncio.run(provider.get_tools())

    assert set(tools) == {"web_fetch", "web_search"}
    fetch_desc = tools["web_fetch"]
    assert fetch_desc.execution_mode == "exclusive"
    assert fetch_desc.capabilities == ("read_only",)
    assert fetch_desc.input_schema["required"] == ["url"]
    assert fetch_desc.input_schema["additionalProperties"] is False
    assert fetch_desc.input_schema["properties"]["url"]["maxLength"] == MAX_URL_LENGTH
    assert "untrusted" in fetch_desc.description

    search_desc = tools["web_search"]
    assert search_desc.execution_mode == "exclusive"
    assert search_desc.capabilities == ("read_only", "search")
    assert search_desc.input_schema["required"] == ["query"]
    assert search_desc.input_schema["additionalProperties"] is False
    assert search_desc.input_schema["properties"]["query"]["maxLength"] == MAX_QUERY_LENGTH
    assert "untrusted" in search_desc.description

    assert provider.health()["available"] is True
    assert provider.health()["fetch_available"] is True
    assert provider.health()["search_available"] is True

    container = _container(
        tmp_path,
        web_fetch_enabled=True,
        web_search_enabled=True,
        web_fetch_api_key="ds-key",
        web_search_api_key="ds-key",
    )
    assert "web_tools" in container.plugin_set.tool_providers
    assert "web_fetch" not in container.plugin_set.tool_providers["core"].entries()
    assert "web_search" not in container.plugin_set.tool_providers["core"].entries()
    agents = {agent.name: agent.allowed_tools for agent in container.plugin_set.agents.agents}
    assert {"web_fetch", "web_search"} <= set(agents["main_agent"])
    assert {"web_fetch", "web_search"} <= set(agents["search_worker"])
    assert "web_fetch" not in agents["navigation_worker"]
    assert "web_search" not in agents["navigation_worker"]


def test_per_tool_availability_is_independent_and_separate_from_policy_disable() -> None:
    search_only = _provider(
        fetch_client=_fetch_client(_ok_fetch_handler, api_key=""),
        search_client=_search_client(_ok_search_handler, api_key="ds-key"),
    )
    assert set(search_only.entries()) == {"web_fetch", "web_search"}
    assert list(asyncio.run(search_only.get_tools())) == ["web_search"]
    assert search_only.health()["available"] is True
    assert search_only.health()["fetch_available"] is False
    assert search_only.health()["search_available"] is True

    # Direct executor call for unavailable tool returns structured "unavailable" (not permission error).
    fetch_unavail = asyncio.run(
        search_only.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com/"},
            validated_arguments={"url": "https://example.com/"},
        )
    )
    assert fetch_unavail.status == "completed"
    assert fetch_unavail.output["status"] == "unavailable"
    assert "未配置" in fetch_unavail.output["message"]

    missing = _provider()
    assert missing.health()["available"] is False
    assert asyncio.run(missing.get_tools()) == {}
    search_unavail = asyncio.run(
        missing.execute(
            tool_name="web_search",
            raw_arguments={"query": "maimai"},
            validated_arguments={"query": "maimai"},
        )
    )
    assert search_unavail.output["status"] == "unavailable"
    assert "未配置" in search_unavail.output["message"]


def test_executors_return_structured_ok_and_error_outputs() -> None:
    provider = _provider(
        fetch_client=_fetch_client(_ok_fetch_handler),
        search_client=_search_client(_ok_search_handler),
    )

    fetch_ok = asyncio.run(
        provider.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com:8443/events/2026?token=secret#top"},
            validated_arguments={"url": "https://example.com:8443/events/2026?token=secret#top"},
        )
    )
    assert fetch_ok.status == "completed"
    assert fetch_ok.output["status"] == "ok"
    assert fetch_ok.output["url"] == "https://example.com:8443/events/2026"
    assert "secret" not in fetch_ok.output["url"]

    search_ok = asyncio.run(
        provider.execute(
            tool_name="web_search",
            raw_arguments={"query": "maimai"},
            validated_arguments={"query": "maimai", "count": None, "ori_question": None},
        )
    )
    assert search_ok.status == "completed"
    assert search_ok.output["status"] == "ok"
    assert search_ok.output["result_count"] == 1
    assert search_ok.output["results"][0]["url"] == "https://example.com/a?p=1"

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    err_provider = _provider(
        fetch_client=_fetch_client(timeout_handler),
        search_client=_search_client(timeout_handler),
    )
    fetch_err = asyncio.run(
        err_provider.execute(
            tool_name="web_fetch",
            raw_arguments={"url": "https://example.com/private?q=1"},
            validated_arguments={"url": "https://example.com/private?q=1"},
        )
    )
    assert fetch_err.output["status"] == "error"
    assert fetch_err.output["error"] == "timeout"
    assert "private" not in fetch_err.output["message"]

    search_err = asyncio.run(
        err_provider.execute(
            tool_name="web_search",
            raw_arguments={"query": "secret-query"},
            validated_arguments={"query": "secret-query"},
        )
    )
    assert search_err.output["status"] == "error"
    assert search_err.output["error"] == "timeout"
    assert "secret-query" not in search_err.output["message"]


def test_url_redaction_and_search_result_url_sanitization() -> None:
    assert redact_url("https://user:pass@example.com:8443/path?token=abc#frag") == "https://example.com"
    assert (
        redact_url("https://user:pass@example.com:8443/path?token=abc#frag", include_path=True)
        == "https://example.com:8443/path"
    )
    assert redact_url("https://[::1]:8443/path?token=abc") == "https://[::1]"
    assert redact_url("https://[::1]:8443/path?token=abc", include_path=True) == "https://[::1]:8443/path"
    assert redact_url("https://example.com:443/a", include_path=True) == "https://example.com/a"
    assert redact_url("not a url") == ""

    assert sanitize_result_url("https://user:pass@example.com:8443/p?id=1#sec") == "https://example.com:8443/p?id=1"
    assert sanitize_result_url("https://example.com:443/p?id=1") == "https://example.com/p?id=1"
    assert sanitize_result_url("ftp://example.com/file") == ""


def test_unified_disabled_tools_policy_applies_to_builtin_plugin_and_mcp_tools() -> None:
    assert is_tool_disabled("web_fetch", ("web_*",)) is True
    assert is_tool_disabled("web_search", ("web_*",)) is True
    assert is_tool_disabled("mcp__amap__route", ("mcp__*",)) is True
    assert is_tool_disabled("list_skills", ("web_*", "mcp__*")) is False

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
            "web_tools": LocalToolProvider(specs=[_echo_spec("web_fetch"), _echo_spec("web_search")]),
            "mcp": _StubMcpProvider("mcp__amap__route"),
        },
        permission_checker=checker,
        strict_schema=True,
        local_provider=LocalToolProvider(),
    )
    allowed = ["list_skills", "web_fetch", "web_search", "mcp__*"]

    all_names = [d["function"]["name"] for d in asyncio.run(registry.tool_definitions(allowed_tools=allowed))]
    assert set(all_names) == {"list_skills", "web_fetch", "web_search", "mcp__amap__route"}

    with tool_run_scope(disabled_tools=("web_*", "mcp__*")):
        filtered = [d["function"]["name"] for d in asyncio.run(registry.tool_definitions(allowed_tools=allowed))]
        assert filtered == ["list_skills"]

        denied_search = asyncio.run(
            registry.execute(call_id="c1", tool_name="web_search", raw_arguments={}, allowed_tools=allowed)
        )
        assert denied_search.status == "failed"
        assert denied_search.output["error"]["type"] == "permission_error"
        assert "tool_disabled:web_search" in denied_search.output["error"]["message"]

        denied_mcp = asyncio.run(
            registry.execute(call_id="c2", tool_name="mcp__amap__route", raw_arguments={}, allowed_tools=allowed)
        )
        assert denied_mcp.status == "failed"
        assert denied_mcp.output["error"]["type"] == "permission_error"

        allowed_builtin = asyncio.run(
            registry.execute(call_id="c3", tool_name="list_skills", raw_arguments={}, allowed_tools=allowed)
        )
        assert allowed_builtin.status == "completed"


def test_container_installs_web_tools_plugin_and_respects_per_tool_flags(tmp_path: Path) -> None:
    enabled = _container(
        tmp_path,
        web_fetch_enabled=True,
        web_search_enabled=True,
        web_fetch_api_key="ds-key",
        web_search_api_key="ds-key",
        web_tools_plugin_config=WebToolsPluginConfig(
            base_url="https://api.deepseek.com/v1",
            timeout_seconds=9.0,
            max_content_chars=4321,
            max_title_chars=256,
            max_response_bytes=1024 * 1024,
            search_default_count=6,
            search_max_count=12,
        ),
    )
    assert enabled.web_fetch_client is not None and enabled.web_fetch_client.enabled is True
    assert enabled.web_search_client is not None and enabled.web_search_client.enabled is True
    assert enabled.web_fetch_client.endpoint == "https://api.deepseek.com/v1/tools/fetch"
    assert enabled.web_search_client.endpoint == "https://api.deepseek.com/v1/tools/search"
    assert enabled.web_search_client.default_count == 6
    assert enabled.web_search_client.max_count == 12
    assert "web_tools" in enabled.plugin_set.tool_providers
    defs = asyncio.run(enabled.tool_registry.tool_definitions(allowed_tools=["web_fetch", "web_search"]))
    assert {item["function"]["name"] for item in defs} == {"web_fetch", "web_search"}

    search_only = _container(
        tmp_path / "search_only",
        web_fetch_enabled=False,
        web_search_enabled=True,
        web_fetch_api_key="ds-key",
        web_search_api_key="ds-key",
    )
    assert search_only.web_fetch_client is None
    assert search_only.web_search_client is not None
    so_defs = asyncio.run(
        search_only.tool_registry.tool_definitions(allowed_tools=["web_fetch", "web_search"])
    )
    assert [item["function"]["name"] for item in so_defs] == ["web_search"]

    both_off = _container(
        tmp_path / "off",
        web_fetch_enabled=False,
        web_search_enabled=False,
        web_fetch_api_key="ds-key",
        web_search_api_key="ds-key",
    )
    assert both_off.web_fetch_client is None
    assert both_off.web_search_client is None
    assert "web_tools" not in both_off.plugin_set.tool_providers
    assert (
        asyncio.run(both_off.tool_registry.tool_definitions(allowed_tools=["web_fetch", "web_search"]))
        == []
    )
    missing = asyncio.run(
        both_off.tool_registry.execute(
            call_id="c1",
            tool_name="web_search",
            raw_arguments={"query": "maimai"},
            allowed_tools=["web_search"],
        )
    )
    assert missing.status == "failed"
    assert missing.output["error"]["type"] == "runtime_error"
    assert "unknown_tool:web_search" in missing.output["error"]["message"]


def test_tool_run_scope_and_http_disabled_tools_isolate_web_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import create_app

    host_calls: list[str] = []
    override_calls: list[str] = []

    def host_handler(request: httpx.Request) -> httpx.Response:
        host_calls.append(request.headers["Authorization"])
        return _json_response({"results": []})

    def override_handler(request: httpx.Request) -> httpx.Response:
        override_calls.append(request.headers["Authorization"])
        return _json_response({"results": []})

    provider = _provider(search_client=_search_client(host_handler, api_key="host-key"))
    with tool_run_scope(services={"web_search_client": _search_client(override_handler, api_key="byok-key")}):
        result = asyncio.run(
            provider.execute(
                tool_name="web_search",
                raw_arguments={"query": "maimai"},
                validated_arguments={"query": "maimai"},
            )
        )

    assert result.output["status"] == "ok"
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
        "WEB_SEARCH_ENABLED": "true",
        "WEB_FETCH_API_KEY": "ds-key",
        "WEB_SEARCH_API_KEY": "ds-key",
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

        off_resp = client.post(
            "/api/chat", json={"message": "hi", "disabled_tools": ["web_search", "web_fetch"]}
        )
        assert off_resp.status_code == 200
        assert "web_search" not in seen_tools[-1]
        assert "web_fetch" not in seen_tools[-1]

        now += 60.0
        on_resp = client.post("/api/chat", json={"message": "hi2"})
        assert on_resp.status_code == 200
        assert "web_search" in seen_tools[-1]
        assert "web_fetch" in seen_tools[-1]


def test_public_api_byok_web_tools_never_uses_host_key(tmp_path: Path) -> None:
    container = _container(
        tmp_path,
        public_api_enabled=True,
        web_fetch_enabled=True,
        web_search_enabled=True,
        web_fetch_api_key="",
        web_search_api_key="",
    )
    assert (
        asyncio.run(container.tool_registry.tool_definitions(allowed_tools=["web_fetch", "web_search"]))
        == []
    )

    lease = ApiKeyLease("sk-caller-byok-key")
    with _public_tool_scope(container, principal="k_test", lease=lease, disabled_tools=[]):
        policy = current_tool_policy()
        assert policy.services["web_fetch_client"].enabled is True
        assert policy.services["web_search_client"].enabled is True
        byok_defs = asyncio.run(
            container.tool_registry.tool_definitions(allowed_tools=["web_fetch", "web_search"])
        )
        assert {item["function"]["name"] for item in byok_defs} == {"web_fetch", "web_search"}
        lease.revoke()
        assert policy.services["web_fetch_client"].enabled is False
        assert policy.services["web_search_client"].enabled is False
        assert (
            asyncio.run(
                container.tool_registry.tool_definitions(allowed_tools=["web_fetch", "web_search"])
            )
            == []
        )

    with _public_tool_scope(
        container,
        principal="k_test",
        lease=ApiKeyLease("sk-caller-byok-key"),
        disabled_tools=["web_search"],
    ):
        policy = current_tool_policy()
        assert policy.services["web_search_client"] is None
        assert policy.services["web_fetch_client"].enabled is True
        defs = asyncio.run(
            container.tool_registry.tool_definitions(allowed_tools=["web_fetch", "web_search"])
        )
        assert [item["function"]["name"] for item in defs] == ["web_fetch"]

    off_container = _container(
        tmp_path / "off",
        public_api_enabled=True,
        web_fetch_enabled=False,
        web_search_enabled=False,
        web_fetch_api_key="host-secret-key",
        web_search_api_key="host-secret-key",
    )
    with _public_tool_scope(
        off_container, principal="k_test", lease=ApiKeyLease("sk-caller-byok-key"), disabled_tools=[]
    ):
        policy = current_tool_policy()
        assert policy.services["web_fetch_client"] is None
        assert policy.services["web_search_client"] is None
        assert (
            asyncio.run(
                off_container.tool_registry.tool_definitions(allowed_tools=["web_fetch", "web_search"])
            )
            == []
        )


def test_chat_config_endpoint_reflects_web_tools_availability(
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
    for key, value in {
        **base_env,
        "WEB_FETCH_ENABLED": "true",
        "WEB_SEARCH_ENABLED": "true",
        "WEB_FETCH_API_KEY": "ds-key",
        "WEB_SEARCH_API_KEY": "ds-key",
    }.items():
        monkeypatch.setenv(key, value)
    expected_image_input = {
        "max_count": 4,
        "max_bytes": 4 * 1024 * 1024,
        "max_total_bytes": 12 * 1024 * 1024,
        "allowed_mime_types": ["image/png", "image/jpeg", "image/webp", "image/gif"],
        "allow_url": True,
    }
    with TestClient(create_app()) as client:
        assert client.get("/api/chat/config").json() == {
            "web_fetch_enabled": True,
            "web_search_enabled": True,
            "image_input": expected_image_input,
        }

    monkeypatch.setenv("WEB_FETCH_ENABLED", "false")
    with TestClient(create_app()) as client:
        assert client.get("/api/chat/config").json() == {
            "web_fetch_enabled": False,
            "web_search_enabled": True,
            "image_input": expected_image_input,
        }

    monkeypatch.setenv("WEB_SEARCH_API_KEY", "")
    monkeypatch.setenv("WEB_FETCH_API_KEY", "")
    with TestClient(create_app()) as client:
        assert client.get("/api/chat/config").json() == {
            "web_fetch_enabled": False,
            "web_search_enabled": False,
            "image_input": expected_image_input,
        }
