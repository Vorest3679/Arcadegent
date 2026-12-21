"""DeepSeek web search client (standalone Search HTTP API).

Calls ``POST <base>/v1/tools/search`` with Bearer auth and returns ranked web
results (``title``, ``url``, ``rerank_score``, ``snippet``, ``summary``).
Request validation, bounded streaming response reads, per-run budgets, and
sanitized logging mirror :mod:`client` while keeping Search rate limits and
quotas independent from Fetch per DeepSeek's API contract.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import logging
import math
from time import monotonic
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit
import weakref

import httpx

from app.domain.web_tools.tools._common import (
    ALLOWED_SCHEMES,
    ApiKeyProvider,
    DEFAULT_MAX_RESPONSE_BYTES,
    DEFAULT_MAX_TITLE_CHARS,
    DEFAULT_PORTS,
    RateLimitCheck,
    derive_tool_endpoint,
    format_host,
    read_bounded_bytes,
    truncate_text,
    validate_base_url,
)

logger = logging.getLogger(__name__)

MAX_QUERY_LENGTH = 10_000
MAX_UPSTREAM_COUNT = 50
DEFAULT_SEARCH_COUNT = 10
DEFAULT_MAX_SEARCH_COUNT = 20
DEFAULT_MAX_SNIPPET_CHARS = 300
DEFAULT_MAX_SUMMARY_CHARS = 1000
_NOT_CONFIGURED_MESSAGE = "网页搜索服务未配置，请联系管理员。"


class WebSearchClientProtocol(Protocol):
    """Narrow interface consumed by ``WebToolsPlugin`` and the ``web_search`` executor."""

    @property
    def enabled(self) -> bool: ...

    async def search(
        self,
        query: object,
        *,
        count: object = None,
        ori_question: object = None,
    ) -> "WebSearchResult": ...


@dataclass(frozen=True)
class WebSearchConfig:
    """Runtime config for the standalone Search endpoint."""

    api_key: str = ""
    base_url: str = "https://api.deepseek.com"
    timeout_seconds: float = 15.0
    default_count: int = DEFAULT_SEARCH_COUNT
    max_count: int = DEFAULT_MAX_SEARCH_COUNT
    max_title_chars: int = DEFAULT_MAX_TITLE_CHARS
    max_snippet_chars: int = DEFAULT_MAX_SNIPPET_CHARS
    max_summary_chars: int = DEFAULT_MAX_SUMMARY_CHARS
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES

    def __post_init__(self) -> None:
        validate_base_url(self.base_url, error_code="invalid_web_search_base_url")
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError("invalid_web_search_timeout_seconds")
        if (
            isinstance(self.max_count, bool)
            or self.max_count < 1
            or self.max_count > MAX_UPSTREAM_COUNT
        ):
            raise ValueError("invalid_web_search_max_count")
        if (
            isinstance(self.default_count, bool)
            or self.default_count < 1
            or self.default_count > self.max_count
        ):
            raise ValueError("invalid_web_search_default_count")
        if isinstance(self.max_title_chars, bool) or self.max_title_chars <= 0:
            raise ValueError("invalid_web_search_max_title_chars")
        if isinstance(self.max_snippet_chars, bool) or self.max_snippet_chars <= 0:
            raise ValueError("invalid_web_search_max_snippet_chars")
        if isinstance(self.max_summary_chars, bool) or self.max_summary_chars <= 0:
            raise ValueError("invalid_web_search_max_summary_chars")
        if isinstance(self.max_response_bytes, bool) or self.max_response_bytes <= 0:
            raise ValueError("invalid_web_search_max_response_bytes")


@dataclass(frozen=True)
class WebSearchItem:
    title: str
    url: str
    rerank_score: float
    snippet: str
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "rerank_score": self.rerank_score,
            "snippet": self.snippet,
            "summary": self.summary,
        }


@dataclass(frozen=True)
class WebSearchResult:
    query: str
    results: tuple[WebSearchItem, ...]


class WebSearchError(Exception):
    """A search failure with a stable code and a model-readable Chinese message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _has_forbidden_control_chars(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if ch in {"\t", "\n", "\r"}:
            continue
        if code < 0x20 or 0x7F <= code <= 0x9F:
            return True
    return False


def validate_query(raw: object) -> str:
    """Validate a search query (1..10,000 non-whitespace characters)."""
    if not isinstance(raw, str):
        raise WebSearchError("invalid_query", "搜索关键词不合法：必须是字符串。")
    query = raw.strip()
    if not query:
        raise WebSearchError("invalid_query", "搜索关键词不能为空。")
    if len(query) > MAX_QUERY_LENGTH:
        raise WebSearchError(
            "invalid_query", f"搜索关键词过长：最多允许 {MAX_QUERY_LENGTH} 个字符。"
        )
    if _has_forbidden_control_chars(query):
        raise WebSearchError("invalid_query", "搜索关键词不合法：不能包含控制字符。")
    return query


def validate_count(raw: object, *, default: int, max_count: int) -> int:
    """Validate optional result count and clamp to server ``max_count``."""
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise WebSearchError("invalid_query", "搜索结果数量不合法：必须是整数。")
    if raw < 1 or raw > MAX_UPSTREAM_COUNT:
        raise WebSearchError(
            "invalid_query", f"搜索结果数量不合法：范围应为 1 到 {MAX_UPSTREAM_COUNT}。"
        )
    return min(raw, max_count)


def validate_ori_question(raw: object) -> str | None:
    """Validate optional original user question."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise WebSearchError("invalid_query", "原始问题参数不合法：必须是字符串。")
    trimmed = raw.strip()
    if not trimmed:
        return None
    if len(trimmed) > MAX_QUERY_LENGTH:
        raise WebSearchError(
            "invalid_query", f"原始问题过长：最多允许 {MAX_QUERY_LENGTH} 个字符。"
        )
    if _has_forbidden_control_chars(trimmed):
        raise WebSearchError("invalid_query", "原始问题参数不合法：不能包含控制字符。")
    return trimmed


def sanitize_result_url(raw: object) -> str:
    """Keep http(s) URL usable for follow-up ``web_fetch`` while stripping userinfo/fragment."""
    if not isinstance(raw, str):
        return ""
    trimmed = raw.strip()
    if not trimmed or any(ch.isspace() or ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in trimmed):
        return ""
    try:
        parsed = urlsplit(trimmed)
        port = parsed.port
    except ValueError:
        return ""
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        return ""
    host = format_host(parsed)
    if not host:
        return ""
    netloc = host
    if port is not None and DEFAULT_PORTS.get(scheme) != port:
        netloc = f"{host}:{port}"
    return urlunsplit((scheme, netloc, parsed.path or "/", parsed.query, ""))


def _parse_score(raw: object) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return 0.0
    value = float(raw)
    if not math.isfinite(value):
        return 0.0
    return round(max(0.0, min(3.0, value)), 3)


class WebSearchClient:
    """Run web searches through the standalone DeepSeek Search endpoint."""

    def __init__(
        self,
        config: WebSearchConfig,
        *,
        api_key_provider: ApiKeyProvider | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        pool_connections: bool = True,
    ) -> None:
        self._config = config
        self._api_key_provider = api_key_provider
        self._transport = transport
        self._pool_connections = pool_connections
        self._endpoint = derive_tool_endpoint(config.base_url, "search")
        self._clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
            weakref.WeakKeyDictionary()
        )

    def _resolve_api_key(self) -> str:
        raw = self._api_key_provider() if self._api_key_provider is not None else self._config.api_key
        return raw.strip() if isinstance(raw, str) else ""

    @property
    def enabled(self) -> bool:
        return bool(self._resolve_api_key())

    @property
    def endpoint(self) -> str:
        return self._endpoint

    @property
    def default_count(self) -> int:
        return self._config.default_count

    @property
    def max_count(self) -> int:
        return self._config.max_count

    @property
    def has_open_clients(self) -> bool:
        return any(not client.is_closed for client in self._clients.values())

    def _http_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        client = self._clients.get(loop)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(
                timeout=self._config.timeout_seconds,
                transport=self._transport,
                follow_redirects=False,
            )
            self._clients[loop] = client
        return client

    async def aclose(self) -> None:
        """Close pooled HTTP clients belonging to the current running loop."""
        loop = asyncio.get_running_loop()
        client = self._clients.pop(loop, None)
        if client is not None and not client.is_closed:
            await client.aclose()

    async def search(
        self,
        query: object,
        *,
        count: object = None,
        ori_question: object = None,
    ) -> WebSearchResult:
        api_key = self._resolve_api_key()
        if not api_key:
            raise WebSearchError("unavailable", _NOT_CONFIGURED_MESSAGE)
        clean_query = validate_query(query)
        clean_count = validate_count(
            count, default=self._config.default_count, max_count=self._config.max_count
        )
        clean_ori = validate_ori_question(ori_question)
        body: dict[str, Any] = {
            "query": clean_query,
            "count": clean_count,
            "need_content": False,
        }
        if clean_ori is not None:
            body["ori_question"] = clean_ori

        started = monotonic()
        status_code: int | None = None
        bytes_read = 0
        try:
            if self._pool_connections:
                client = self._http_client()
                async with client.stream(
                    "POST",
                    self._endpoint,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json=body,
                ) as response:
                    status_code = response.status_code
                    if not 200 <= status_code < 300:
                        raise _upstream_error(status_code)
                    raw_body = await read_bounded_bytes(
                        response,
                        self._config.max_response_bytes,
                        on_too_large=WebSearchError,
                        too_large_args=("too_large", "搜索响应过大，请缩小查询范围。"),
                    )
                    bytes_read = len(raw_body)
            else:
                async with httpx.AsyncClient(
                    timeout=self._config.timeout_seconds,
                    transport=self._transport,
                    follow_redirects=False,
                ) as client:
                    async with client.stream(
                        "POST",
                        self._endpoint,
                        headers={"Authorization": f"Bearer {api_key}"},
                        json=body,
                    ) as response:
                        status_code = response.status_code
                        if not 200 <= status_code < 300:
                            raise _upstream_error(status_code)
                        raw_body = await read_bounded_bytes(
                            response,
                            self._config.max_response_bytes,
                            on_too_large=WebSearchError,
                            too_large_args=("too_large", "搜索响应过大，请缩小查询范围。"),
                        )
                        bytes_read = len(raw_body)
        except WebSearchError as exc:
            self._log_failure(status_code=status_code, error_code=exc.code, started=started)
            raise
        except httpx.TimeoutException:
            self._log_failure(status_code=status_code, error_code="timeout", started=started)
            raise WebSearchError("timeout", "网页搜索超时，请稍后重试。") from None
        except httpx.HTTPError:
            self._log_failure(status_code=status_code, error_code="transport_error", started=started)
            raise WebSearchError("transport_error", "网页搜索服务连接失败，请稍后重试。") from None

        try:
            payload = json.loads(raw_body)
        except (ValueError, UnicodeDecodeError):
            self._log_failure(status_code=status_code, error_code="invalid_response", started=started)
            raise WebSearchError("invalid_response", "网页搜索服务返回异常，请稍后重试。") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            self._log_failure(status_code=status_code, error_code="invalid_response", started=started)
            raise WebSearchError("invalid_response", "网页搜索服务返回异常，请稍后重试。")

        items: list[WebSearchItem] = []
        for entry in payload["results"][:clean_count]:
            if not isinstance(entry, dict):
                continue
            url = sanitize_result_url(entry.get("url"))
            if not url:
                continue
            items.append(
                WebSearchItem(
                    title=truncate_text(entry.get("title"), self._config.max_title_chars),
                    url=url,
                    rerank_score=_parse_score(entry.get("rerank_score")),
                    snippet=truncate_text(entry.get("snippet"), self._config.max_snippet_chars),
                    summary=truncate_text(entry.get("summary"), self._config.max_summary_chars),
                )
            )
        elapsed_ms = int((monotonic() - started) * 1000)
        logger.info(
            "web_search.completed status=%s elapsed_ms=%s bytes=%s requested_count=%s result_count=%s",
            status_code,
            elapsed_ms,
            bytes_read,
            clean_count,
            len(items),
        )
        return WebSearchResult(query=clean_query, results=tuple(items))

    def _log_failure(
        self,
        *,
        status_code: int | None,
        error_code: str,
        started: float,
    ) -> None:
        elapsed_ms = int((monotonic() - started) * 1000)
        logger.warning(
            "web_search.failed status=%s error_code=%s elapsed_ms=%s",
            status_code,
            error_code,
            elapsed_ms,
        )


class GuardedWebSearchClient:
    """Enforce per-run search call budgets and independent per-client rate limiting."""

    def __init__(
        self,
        delegate: WebSearchClientProtocol,
        *,
        max_calls: int,
        rate_limit_check: RateLimitCheck | None = None,
        rate_limit_key: str = "",
        default_count: int = DEFAULT_SEARCH_COUNT,
        max_count: int = DEFAULT_MAX_SEARCH_COUNT,
    ) -> None:
        if isinstance(max_calls, bool) or max_calls < 1:
            raise ValueError("invalid_web_search_max_calls_per_run")
        self._delegate = delegate
        self._max_calls = max_calls
        self._rate_limit_check = rate_limit_check
        self._rate_limit_key = rate_limit_key
        self._default_count = default_count
        self._max_count = max_count
        self._calls_used = 0

    @property
    def enabled(self) -> bool:
        return self._delegate.enabled

    @property
    def calls_used(self) -> int:
        return self._calls_used

    async def search(
        self,
        query: object,
        *,
        count: object = None,
        ori_question: object = None,
    ) -> WebSearchResult:
        if not self.enabled:
            raise WebSearchError("unavailable", _NOT_CONFIGURED_MESSAGE)
        # Validate inputs before charging quota so malformed arguments do not burn calls.
        clean_query = validate_query(query)
        clean_count = validate_count(count, default=self._default_count, max_count=self._max_count)
        clean_ori = validate_ori_question(ori_question)
        if self._calls_used >= self._max_calls:
            raise WebSearchError(
                "call_limit_exceeded",
                f"本次对话网页搜索次数已达上限（最多 {self._max_calls} 次），请基于已有信息作答。",
            )
        if self._rate_limit_check is not None:
            retry_after = self._rate_limit_check(self._rate_limit_key)
            if retry_after is not None:
                raise WebSearchError(
                    "rate_limited",
                    f"网页搜索请求过于频繁，请约 {retry_after} 秒后再试。",
                )
        # Intentionally charge per-run budget before the network call so upstream
        # 5xx/timeouts cannot trigger an unbounded retry storm within one turn.
        self._calls_used += 1
        return await self._delegate.search(
            clean_query,
            count=clean_count,
            ori_question=clean_ori,
        )


def _upstream_error(status_code: int) -> WebSearchError:
    if status_code in {401, 403}:
        return WebSearchError("auth_failed", "网页搜索服务认证失败，请联系管理员检查配置。")
    if status_code == 402:
        return WebSearchError("insufficient_balance", "网页搜索服务余额不足，请联系管理员。")
    if status_code in {400, 422}:
        return WebSearchError("invalid_query", "网页搜索失败：查询参数不合法。")
    if status_code == 408:
        return WebSearchError("timeout", "网页搜索超时，请稍后重试。")
    if status_code == 413:
        return WebSearchError("too_large", "搜索请求或响应过大，请精简关键词。")
    if status_code == 429:
        return WebSearchError("rate_limited", "网页搜索请求过于频繁，请稍后重试。")
    if 500 <= status_code < 600:
        return WebSearchError("upstream_unavailable", "网页搜索服务暂时不可用，请稍后重试。")
    return WebSearchError("upstream_error", "网页搜索失败，无法完成此次查询。")


__all__ = [
    "DEFAULT_MAX_SEARCH_COUNT",
    "DEFAULT_MAX_SNIPPET_CHARS",
    "DEFAULT_MAX_SUMMARY_CHARS",
    "DEFAULT_SEARCH_COUNT",
    "GuardedWebSearchClient",
    "MAX_QUERY_LENGTH",
    "MAX_UPSTREAM_COUNT",
    "WebSearchClient",
    "WebSearchClientProtocol",
    "WebSearchConfig",
    "WebSearchError",
    "WebSearchItem",
    "WebSearchResult",
    "sanitize_result_url",
    "validate_count",
    "validate_ori_question",
    "validate_query",
]
