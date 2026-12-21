"""Optional ``web_fetch`` plugin backed by DeepSeek's standalone Fetch API.

Keeps external paid-API credentials, configuration validation and service
availability inside a standalone plugin rather than the agent kernel's builtin
tools. Policy disabling (``plugins.yaml`` or per-run ``disabled_tools``) stays
separate from service availability (whether the active context holds a
configured client).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator

from app.agent.plugins import LocalToolProvider, Plugin, PluginConfig, PluginInfo
from app.agent.tools.base import ToolDescriptor
from app.domain.web_fetch.tools import (
    DEFAULT_MAX_CONTENT_CHARS,
    DEFAULT_MAX_RESPONSE_BYTES,
    DEFAULT_MAX_TITLE_CHARS,
    WebFetchClient,
    WebFetchClientProtocol,
    WebFetchConfig,
    web_fetch_tool_spec,
)


class WebFetchPluginConfig(PluginConfig):
    """Configuration values for the ``web_fetch`` plugin (from ``plugins.yaml``)."""

    api_key: SecretStr = SecretStr("")
    base_url: str = "https://api.deepseek.com"
    timeout_seconds: float = Field(15.0, gt=0)
    max_content_chars: int = Field(DEFAULT_MAX_CONTENT_CHARS, gt=0)
    max_title_chars: int = Field(DEFAULT_MAX_TITLE_CHARS, gt=0)
    max_response_bytes: int = Field(DEFAULT_MAX_RESPONSE_BYTES, gt=0)
    requests_per_minute: int = Field(20, ge=1)
    max_calls_per_run: int = Field(5, ge=1)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        trimmed = value.strip()
        try:
            parsed = urlsplit(trimmed)
            _ = parsed.port
        except ValueError:
            raise ValueError("invalid_web_fetch_base_url") from None
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ValueError("invalid_web_fetch_base_url")
        return trimmed

    def to_web_fetch_config(self, *, api_key_override: str | None = None) -> WebFetchConfig:
        raw_key = (
            api_key_override
            if api_key_override is not None
            else self.api_key.get_secret_value()
        )
        return WebFetchConfig(
            api_key=raw_key,
            base_url=self.base_url,
            timeout_seconds=self.timeout_seconds,
            max_content_chars=self.max_content_chars,
            max_title_chars=self.max_title_chars,
            max_response_bytes=self.max_response_bytes,
        )


class WebFetchToolProvider(LocalToolProvider):
    """Availability-aware tool provider for ``web_fetch``.

    ``entries()`` always reports the plugin's declared tool so health checks
    show the contribution alongside ``secrets.api_key``, while ``get_tools()``
    exposes ``web_fetch`` only when the active context has an enabled client
    (host key or per-run BYOK lease). Unconfigured service availability stays
    distinct from policy-level ``disabled_tools``.
    """

    async def get_tools(self) -> dict[str, ToolDescriptor]:
        client: WebFetchClientProtocol | None = self._context.get("web_fetch_client")
        if client is None or not client.enabled:
            return {}
        return await super().get_tools()

    def health(self) -> dict[str, Any]:
        client: WebFetchClientProtocol | None = self._context.get("web_fetch_client")
        return {
            **super().health(),
            "available": bool(client is not None and client.enabled),
        }


class WebFetchPlugin(Plugin):
    """Standalone optional plugin contributing the ``web_fetch`` tool."""

    info = PluginInfo(
        name="web_fetch",
        version="1.0.0",
        description="Fetch single http(s) web pages through the DeepSeek Fetch API.",
    )
    config_model = WebFetchPluginConfig

    def __init__(self, *, client: WebFetchClientProtocol | None = None) -> None:
        self._client = client

    def tools(self, config: WebFetchPluginConfig) -> WebFetchToolProvider:
        client = self._client or WebFetchClient(config.to_web_fetch_config())
        return WebFetchToolProvider(
            specs=[web_fetch_tool_spec()],
            services={"web_fetch_client": client},
        )


__all__ = [
    "WebFetchPlugin",
    "WebFetchPluginConfig",
    "WebFetchToolProvider",
]
