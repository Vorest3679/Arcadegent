"""DeepSeek web fetch client (standalone Fetch HTTP API).

The standalone Fetch API accepts one URL and returns the page title and
Markdown body: ``POST <base>/v1/tools/fetch`` with ``{"url": "..."}``. It is
separate from the chat-completion server-side reading tool, which cannot be
combined with custom tools.

Failures are translated into short, model-readable Chinese messages that never
include the target URL, its query string or the API key. Tests inject an
``httpx.MockTransport`` through ``transport``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import logging
import math
from time import monotonic
from typing import Protocol
from urllib.parse import SplitResult, urlsplit, urlunsplit
import weakref

import httpx

logger = logging.getLogger(__name__)

MAX_URL_LENGTH = 8192
DEFAULT_MAX_CONTENT_CHARS = 12000
DEFAULT_MAX_TITLE_CHARS = 512
DEFAULT_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_DEFAULT_PORTS = {"http": 80, "https": 443}
_NOT_CONFIGURED_MESSAGE = "网页抓取服务未配置，请联系管理员。"


class ApiKeyProvider(Protocol):
    """Supplies an ephemeral API key (returns ``None`` once revoked)."""

    def __call__(self) -> str | None: ...


class WebFetchRateLimitCheck(Protocol):
    """Returns retry-after seconds when limited, or ``None`` when allowed."""

    def __call__(self, key: str) -> int | None: ...


class WebFetchClientProtocol(Protocol):
    """Narrow interface consumed by ``WebFetchPlugin`` and its tool executor."""

    @property
    def enabled(self) -> bool: ...

    async def fetch(self, url: object) -> "WebFetchResult": ...


@dataclass(frozen=True)
class WebFetchConfig:
    """Runtime config for the standalone Fetch endpoint."""

    api_key: str = ""
    base_url: str = "https://api.deepseek.com"
    timeout_seconds: float = 15.0
    max_content_chars: int = DEFAULT_MAX_CONTENT_CHARS
    max_title_chars: int = DEFAULT_MAX_TITLE_CHARS
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES

    def __post_init__(self) -> None:
        base = self.base_url.strip()
        try:
            parsed = urlsplit(base)
            _ = parsed.port
        except ValueError:
            raise ValueError("invalid_web_fetch_base_url") from None
        if parsed.scheme.lower() not in _ALLOWED_SCHEMES or not parsed.hostname:
            raise ValueError("invalid_web_fetch_base_url")
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError("invalid_web_fetch_timeout_seconds")
        if isinstance(self.max_content_chars, bool) or self.max_content_chars <= 0:
            raise ValueError("invalid_web_fetch_max_content_chars")
        if isinstance(self.max_title_chars, bool) or self.max_title_chars <= 0:
            raise ValueError("invalid_web_fetch_max_title_chars")
        if isinstance(self.max_response_bytes, bool) or self.max_response_bytes <= 0:
            raise ValueError("invalid_web_fetch_max_response_bytes")


@dataclass(frozen=True)
class WebFetchResult:
    title: str
    content: str
    truncated: bool = False


class WebFetchError(Exception):
    """A fetch failure with a stable code and a model-readable Chinese message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _format_host(parsed: SplitResult) -> str:
    hostname = parsed.hostname or ""
    if not hostname:
        return ""
    if ":" in hostname:
        return f"[{hostname}]"
    return hostname


def redact_url(raw: str, *, include_path: bool = False) -> str:
    """Return a sanitized URL without userinfo, query or fragment.

    By default only ``scheme://host`` is kept (safe for logs and errors). When
    ``include_path=True``, non-default port and path are preserved so the model
    can cite the fetched page accurately without leaking query parameters.
    """
    try:
        parsed = urlsplit(raw.strip())
        port = parsed.port
    except (AttributeError, ValueError):
        return ""
    scheme = parsed.scheme.lower()
    host = _format_host(parsed)
    if not scheme or not host:
        return ""
    if not include_path:
        return f"{scheme}://{host}"
    netloc = host
    if port is not None and _DEFAULT_PORTS.get(scheme) != port:
        netloc = f"{host}:{port}"
    return urlunsplit((scheme, netloc, parsed.path or "/", "", ""))


def validate_url(raw: object) -> str:
    """Validate one model-supplied URL and return the trimmed target.

    Error messages describe the reason only; they never echo the URL or its
    query string.
    """
    if not isinstance(raw, str):
        raise WebFetchError("invalid_url", "URL 不合法：必须是字符串。")
    url = raw.strip()
    if not url:
        raise WebFetchError("invalid_url", "URL 不合法：不能为空。")
    if len(url) > MAX_URL_LENGTH:
        raise WebFetchError("invalid_url", f"URL 过长：最多允许 {MAX_URL_LENGTH} 个字符。")
    if any(ch.isspace() or ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in url):
        raise WebFetchError("invalid_url", "URL 不合法：不能包含空白或控制字符。")
    try:
        parsed: SplitResult = urlsplit(url)
        # Accessing ``port`` forces validation of a malformed port.
        _ = parsed.port
    except ValueError:
        raise WebFetchError("invalid_url", "URL 不合法：无法解析。") from None
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        raise WebFetchError("invalid_url", "URL 不合法：仅支持 http 或 https 链接。")
    if not parsed.hostname:
        raise WebFetchError("invalid_url", "URL 不合法：缺少主机名。")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise WebFetchError("invalid_url", "URL 不合法：不允许包含用户名或密码。")
    return url


def _derive_fetch_endpoint(base_url: str) -> str:
    parsed = urlsplit(base_url.strip())
    path = parsed.path.rstrip("/")
    if path.endswith("/v1/tools/fetch"):
        target_path = path
    elif path.endswith("/v1"):
        target_path = f"{path}/tools/fetch"
    else:
        target_path = f"{path}/v1/tools/fetch"
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, target_path, "", ""))


def _truncate_title(raw_title: object, limit: int) -> str:
    if not isinstance(raw_title, str):
        return ""
    title = raw_title.strip()
    if len(title) <= limit:
        return title
    return f"{title[: max(1, limit - 1)].rstrip()}…"


async def _read_bounded_bytes(response: httpx.Response, max_bytes: int) -> bytes:
    raw_length = response.headers.get("content-length")
    if raw_length is not None:
        try:
            declared = int(raw_length)
        except ValueError:
            declared = -1
        if declared > max_bytes:
            raise WebFetchError("too_large", "网页内容过大，无法抓取。")
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise WebFetchError("too_large", "网页内容过大，无法抓取。")
        chunks.append(chunk)
    return b"".join(chunks)


class WebFetchClient:
    """Fetch one page through the standalone DeepSeek Fetch endpoint."""

    def __init__(
        self,
        config: WebFetchConfig,
        *,
        api_key_provider: ApiKeyProvider | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        pool_connections: bool = True,
    ) -> None:
        self._config = config
        self._api_key_provider = api_key_provider
        self._transport = transport
        self._pool_connections = pool_connections
        self._endpoint = _derive_fetch_endpoint(config.base_url)
        # Keep one AsyncClient per running loop so production reuses TLS pools
        # while tests running sequential asyncio.run() calls never hit closed loops.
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
    def max_content_chars(self) -> int:
        return self._config.max_content_chars

    @property
    def endpoint(self) -> str:
        return self._endpoint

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

    async def fetch(self, url: object) -> WebFetchResult:
        api_key = self._resolve_api_key()
        if not api_key:
            raise WebFetchError("unavailable", _NOT_CONFIGURED_MESSAGE)
        target = validate_url(url)
        host = _format_host(urlsplit(target))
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
                    json={"url": target},
                ) as response:
                    status_code = response.status_code
                    if not 200 <= status_code < 300:
                        raise _upstream_error(status_code)
                    raw_body = await _read_bounded_bytes(response, self._config.max_response_bytes)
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
                        json={"url": target},
                    ) as response:
                        status_code = response.status_code
                        if not 200 <= status_code < 300:
                            raise _upstream_error(status_code)
                        raw_body = await _read_bounded_bytes(
                            response, self._config.max_response_bytes
                        )
                        bytes_read = len(raw_body)
        except WebFetchError as exc:
            self._log_failure(host=host, status_code=status_code, error_code=exc.code, started=started)
            raise
        except httpx.TimeoutException:
            self._log_failure(host=host, status_code=status_code, error_code="timeout", started=started)
            raise WebFetchError("timeout", "网页抓取超时，请稍后重试。") from None
        except httpx.HTTPError:
            self._log_failure(
                host=host, status_code=status_code, error_code="transport_error", started=started
            )
            raise WebFetchError("transport_error", "网页抓取服务连接失败，请稍后重试。") from None

        try:
            payload = json.loads(raw_body)
        except (ValueError, UnicodeDecodeError):
            self._log_failure(
                host=host, status_code=status_code, error_code="invalid_response", started=started
            )
            raise WebFetchError("invalid_response", "网页抓取服务返回异常，请稍后重试。") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("content"), str):
            self._log_failure(
                host=host, status_code=status_code, error_code="invalid_response", started=started
            )
            raise WebFetchError("invalid_response", "网页抓取服务返回异常，请稍后重试。")

        raw_content: str = payload["content"]
        title = _truncate_title(payload.get("title"), self._config.max_title_chars)
        limit = self._config.max_content_chars
        truncated = len(raw_content) > limit
        content = raw_content
        if truncated:
            content = f"{raw_content[:limit]}\n…[内容已截断，仅保留前 {limit} 个字符]…"
        elapsed_ms = int((monotonic() - started) * 1000)
        logger.info(
            "web_fetch.completed host=%s status=%s elapsed_ms=%s bytes=%s content_chars=%s truncated=%s",
            host,
            status_code,
            elapsed_ms,
            bytes_read,
            len(raw_content),
            truncated,
        )
        return WebFetchResult(title=title, content=content, truncated=truncated)

    def _log_failure(
        self,
        *,
        host: str,
        status_code: int | None,
        error_code: str,
        started: float,
    ) -> None:
        elapsed_ms = int((monotonic() - started) * 1000)
        logger.warning(
            "web_fetch.failed host=%s status=%s error_code=%s elapsed_ms=%s",
            host,
            status_code,
            error_code,
            elapsed_ms,
        )


class GuardedWebFetchClient:
    """Enforce per-run call budgets and optional per-client rate limiting."""

    def __init__(
        self,
        delegate: WebFetchClientProtocol,
        *,
        max_calls: int,
        rate_limit_check: WebFetchRateLimitCheck | None = None,
        rate_limit_key: str = "",
    ) -> None:
        if isinstance(max_calls, bool) or max_calls < 1:
            raise ValueError("invalid_web_fetch_max_calls_per_run")
        self._delegate = delegate
        self._max_calls = max_calls
        self._rate_limit_check = rate_limit_check
        self._rate_limit_key = rate_limit_key
        self._calls_used = 0

    @property
    def enabled(self) -> bool:
        return self._delegate.enabled

    @property
    def calls_used(self) -> int:
        return self._calls_used

    async def fetch(self, url: object) -> WebFetchResult:
        if not self.enabled:
            raise WebFetchError("unavailable", _NOT_CONFIGURED_MESSAGE)
        # Validate before charging quota so malformed URLs do not burn calls.
        target = validate_url(url)
        if self._calls_used >= self._max_calls:
            raise WebFetchError(
                "call_limit_exceeded",
                f"本次对话网页抓取次数已达上限（最多 {self._max_calls} 次），请基于已有信息作答。",
            )
        if self._rate_limit_check is not None:
            retry_after = self._rate_limit_check(self._rate_limit_key)
            if retry_after is not None:
                raise WebFetchError(
                    "rate_limited",
                    f"网页抓取请求过于频繁，请约 {retry_after} 秒后再试。",
                )
        self._calls_used += 1
        return await self._delegate.fetch(target)


def _upstream_error(status_code: int) -> WebFetchError:
    if status_code in {401, 403}:
        return WebFetchError("auth_failed", "网页抓取服务认证失败，请联系管理员检查配置。")
    if status_code == 402:
        return WebFetchError("insufficient_balance", "网页抓取服务余额不足，请联系管理员。")
    if status_code in {400, 422}:
        return WebFetchError("invalid_url", "网页抓取失败：URL 或参数不合法。")
    if status_code == 404:
        return WebFetchError("not_found", "网页抓取失败：无法获取该页面或内容不受支持。")
    if status_code == 408:
        return WebFetchError("timeout", "网页抓取超时，请稍后重试。")
    if status_code == 413:
        return WebFetchError("too_large", "网页内容过大，无法抓取。")
    if status_code == 429:
        return WebFetchError("rate_limited", "网页抓取请求过于频繁，请稍后重试。")
    if 500 <= status_code < 600:
        return WebFetchError("upstream_unavailable", "网页抓取服务暂时不可用，请稍后重试。")
    # 3xx redirects and other non-retryable 4xx statuses must not tell the model to retry blindly.
    return WebFetchError("upstream_error", "网页抓取失败，无法读取该页面。")


__all__ = [
    "ApiKeyProvider",
    "DEFAULT_MAX_CONTENT_CHARS",
    "DEFAULT_MAX_RESPONSE_BYTES",
    "DEFAULT_MAX_TITLE_CHARS",
    "GuardedWebFetchClient",
    "MAX_URL_LENGTH",
    "WebFetchClient",
    "WebFetchClientProtocol",
    "WebFetchConfig",
    "WebFetchError",
    "WebFetchRateLimitCheck",
    "WebFetchResult",
    "redact_url",
    "validate_url",
]
