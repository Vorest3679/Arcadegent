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

from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

import httpx

MAX_URL_LENGTH = 8192
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_NOT_CONFIGURED_MESSAGE = "网页抓取服务未配置，请联系管理员。"


@dataclass(frozen=True)
class WebFetchConfig:
    """Runtime config for the standalone Fetch endpoint."""

    api_key: str = ""
    base_url: str = "https://api.deepseek.com"
    timeout_seconds: float = 15.0
    max_content_chars: int = 12000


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


def redact_url(raw: str) -> str:
    """Return only ``scheme://host`` (never path, query, fragment or userinfo)."""
    try:
        parsed = urlsplit(raw.strip())
    except (AttributeError, ValueError):
        return ""
    host = parsed.hostname or ""
    if not parsed.scheme or not host:
        return ""
    return f"{parsed.scheme.lower()}://{host}"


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
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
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


class WebFetchClient:
    """Fetch one page through the standalone DeepSeek Fetch endpoint."""

    def __init__(
        self,
        config: WebFetchConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._transport = transport

    @property
    def enabled(self) -> bool:
        return bool(self._config.api_key.strip())

    @property
    def max_content_chars(self) -> int:
        return self._config.max_content_chars

    @property
    def endpoint(self) -> str:
        base = self._config.base_url.strip().rstrip("/")
        if base.endswith("/v1/tools/fetch"):
            return base
        if base.endswith("/v1"):
            return f"{base}/tools/fetch"
        return f"{base}/v1/tools/fetch"

    async def fetch(self, url: object) -> WebFetchResult:
        if not self.enabled:
            raise WebFetchError("unavailable", _NOT_CONFIGURED_MESSAGE)
        target = validate_url(url)
        try:
            async with httpx.AsyncClient(
                timeout=self._config.timeout_seconds,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    self.endpoint,
                    headers={"Authorization": f"Bearer {self._config.api_key}"},
                    json={"url": target},
                )
        except httpx.TimeoutException:
            raise WebFetchError("timeout", "网页抓取超时，请稍后重试。") from None
        except httpx.HTTPError:
            raise WebFetchError("transport_error", "网页抓取服务连接失败，请稍后重试。") from None

        if not 200 <= response.status_code < 300:
            raise _upstream_error(response.status_code)

        try:
            payload = response.json()
        except ValueError:
            raise WebFetchError("invalid_response", "网页抓取服务返回异常，请稍后重试。") from None
        if not isinstance(payload, dict):
            raise WebFetchError("invalid_response", "网页抓取服务返回异常，请稍后重试。")
        raw_content = payload.get("content")
        if not isinstance(raw_content, str):
            raise WebFetchError("invalid_response", "网页抓取服务返回异常，请稍后重试。")
        raw_title = payload.get("title")
        title = raw_title.strip() if isinstance(raw_title, str) else ""

        limit = self._config.max_content_chars
        truncated = len(raw_content) > limit
        content = raw_content
        if truncated:
            content = f"{raw_content[:limit]}\n…[内容已截断，仅保留前 {limit} 个字符]…"
        return WebFetchResult(title=title, content=content, truncated=truncated)


def _upstream_error(status_code: int) -> WebFetchError:
    if status_code in {401, 403}:
        return WebFetchError("auth_failed", "网页抓取服务认证失败，请联系管理员检查配置。")
    if status_code == 400:
        return WebFetchError("invalid_url", "网页抓取失败：URL 不合法。")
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
    return WebFetchError("upstream_error", "网页抓取失败，请稍后重试。")


__all__ = [
    "MAX_URL_LENGTH",
    "WebFetchClient",
    "WebFetchConfig",
    "WebFetchError",
    "WebFetchResult",
    "redact_url",
    "validate_url",
]
