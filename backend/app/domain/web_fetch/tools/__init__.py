"""Web fetch plugin tools and HTTP client."""

from app.domain.web_fetch.tools.client import (
    ApiKeyProvider,
    DEFAULT_MAX_CONTENT_CHARS,
    DEFAULT_MAX_RESPONSE_BYTES,
    DEFAULT_MAX_TITLE_CHARS,
    GuardedWebFetchClient,
    MAX_URL_LENGTH,
    WebFetchClient,
    WebFetchClientProtocol,
    WebFetchConfig,
    WebFetchError,
    WebFetchRateLimitCheck,
    WebFetchResult,
    redact_url,
    validate_url,
)
from app.domain.web_fetch.tools.web_fetch_tool import SCHEMA_PATH, execute, web_fetch_tool_spec

__all__ = [
    "ApiKeyProvider",
    "DEFAULT_MAX_CONTENT_CHARS",
    "DEFAULT_MAX_RESPONSE_BYTES",
    "DEFAULT_MAX_TITLE_CHARS",
    "GuardedWebFetchClient",
    "MAX_URL_LENGTH",
    "SCHEMA_PATH",
    "WebFetchClient",
    "WebFetchClientProtocol",
    "WebFetchConfig",
    "WebFetchError",
    "WebFetchRateLimitCheck",
    "WebFetchResult",
    "execute",
    "redact_url",
    "validate_url",
    "web_fetch_tool_spec",
]
