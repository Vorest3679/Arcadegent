"""Optional DeepSeek web search and web fetch plugin."""

from app.domain.web_tools.plugin import (
    WebToolsPlugin,
    WebToolsPluginConfig,
    WebToolsProvider,
)

__all__ = [
    "WebToolsPlugin",
    "WebToolsPluginConfig",
    "WebToolsProvider",
]
