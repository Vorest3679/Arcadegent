"""Optional DeepSeek web fetch plugin."""

from app.domain.web_fetch.plugin import (
    WebFetchPlugin,
    WebFetchPluginConfig,
    WebFetchToolProvider,
)

__all__ = [
    "WebFetchPlugin",
    "WebFetchPluginConfig",
    "WebFetchToolProvider",
]
