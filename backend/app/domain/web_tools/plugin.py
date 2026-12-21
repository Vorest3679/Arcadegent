"""Optional ``web_tools`` plugin backed by DeepSeek's standalone Search & Fetch APIs.

Keeps external paid-API credentials, configuration validation and per-tool
availability inside one standalone plugin rather than the agent kernel.
Policy disabling (``plugins.yaml`` or per-run ``disabled_tools``) stays
separate from service availability (whether the active context holds an
enabled client for each tool).
"""

from __future__ import annotations

from typing import Any

from pydantic import Field, SecretStr, field_validator, model_validator

from app.agent.plugins import LocalToolProvider, Plugin, PluginConfig, PluginInfo
from app.agent.tools.base import ToolDescriptor
from app.domain.web_tools.tools import (
    DEFAULT_MAX_CONTENT_CHARS,
    DEFAULT_MAX_RESPONSE_BYTES,
    DEFAULT_MAX_SEARCH_COUNT,
    DEFAULT_MAX_SUMMARY_CHARS,
    DEFAULT_MAX_TITLE_CHARS,
    DEFAULT_SEARCH_COUNT,
    MAX_UPSTREAM_COUNT,
    WebFetchClient,
    WebFetchClientProtocol,
    WebFetchConfig,
    WebSearchClient,
    WebSearchClientProtocol,
    WebSearchConfig,
    web_fetch_tool_spec,
    web_search_tool_spec,
)
from app.domain.web_tools.tools._common import validate_base_url


class WebToolsPluginConfig(PluginConfig):
    """Configuration values for the ``web_tools`` plugin (from ``plugins.yaml``)."""

    # Shared DeepSeek Search & Fetch API connection settings.
    api_key: SecretStr = SecretStr("")
    base_url: str = "https://api.deepseek.com"
    timeout_seconds: float = Field(15.0, gt=0)

    # Fetch-specific limits and quotas (backward-compatible with WEB_FETCH_* env vars).
    fetch_enabled: bool = True
    max_content_chars: int = Field(DEFAULT_MAX_CONTENT_CHARS, gt=0)
    max_title_chars: int = Field(DEFAULT_MAX_TITLE_CHARS, gt=0)
    max_response_bytes: int = Field(DEFAULT_MAX_RESPONSE_BYTES, gt=0)
    requests_per_minute: int = Field(20, ge=1)
    max_calls_per_run: int = Field(5, ge=1)

    # Search-specific limits and independent quotas (DeepSeek Search & Fetch rate-limit separately).
    search_enabled: bool = True
    search_api_key: SecretStr = SecretStr("")
    search_base_url: str = ""
    search_timeout_seconds: float = Field(15.0, gt=0)
    search_default_count: int = Field(DEFAULT_SEARCH_COUNT, ge=1, le=MAX_UPSTREAM_COUNT)
    search_max_count: int = Field(DEFAULT_MAX_SEARCH_COUNT, ge=1, le=MAX_UPSTREAM_COUNT)
    search_max_summary_chars: int = Field(DEFAULT_MAX_SUMMARY_CHARS, gt=0)
    search_max_response_bytes: int = Field(DEFAULT_MAX_RESPONSE_BYTES, gt=0)
    search_requests_per_minute: int = Field(20, ge=1)
    search_max_calls_per_run: int = Field(5, ge=1)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        return validate_base_url(value, error_code="invalid_web_fetch_base_url")

    @field_validator("search_base_url")
    @classmethod
    def _validate_search_base_url(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            return ""
        return validate_base_url(trimmed, error_code="invalid_web_search_base_url")

    @model_validator(mode="after")
    def _validate_search_count_bounds(self) -> "WebToolsPluginConfig":
        if self.search_default_count > self.search_max_count:
            raise ValueError("invalid_web_search_default_count")
        return self

    def effective_search_base_url(self) -> str:
        return self.search_base_url or self.base_url

    def to_web_fetch_config(
        self,
        *,
        api_key_override: str | None = None,
        base_url_override: str | None = None,
    ) -> WebFetchConfig:
        raw_key = (
            api_key_override
            if api_key_override is not None
            else self.api_key.get_secret_value()
        )
        return WebFetchConfig(
            api_key=raw_key,
            base_url=base_url_override if base_url_override is not None else self.base_url,
            timeout_seconds=self.timeout_seconds,
            max_content_chars=self.max_content_chars,
            max_title_chars=self.max_title_chars,
            max_response_bytes=self.max_response_bytes,
        )

    def to_web_search_config(
        self,
        *,
        api_key_override: str | None = None,
        base_url_override: str | None = None,
    ) -> WebSearchConfig:
        if api_key_override is not None:
            raw_key = api_key_override
        else:
            raw_key = (
                self.search_api_key.get_secret_value().strip()
                or self.api_key.get_secret_value()
            )
        return WebSearchConfig(
            api_key=raw_key,
            base_url=(
                base_url_override
                if base_url_override is not None
                else self.effective_search_base_url()
            ),
            timeout_seconds=self.search_timeout_seconds,
            default_count=self.search_default_count,
            max_count=self.search_max_count,
            max_title_chars=self.max_title_chars,
            max_summary_chars=self.search_max_summary_chars,
            max_response_bytes=self.search_max_response_bytes,
        )


class WebToolsProvider(LocalToolProvider):
    """Availability-aware tool provider for ``web_fetch`` and ``web_search``.

    ``entries()`` always reports both declared tools so health checks show the
    plugin's contributions alongside secret status, while ``get_tools()``
    exposes each tool independently only when the active context holds an
    enabled client for that tool (host key or per-run BYOK lease).
    """

    def _is_fetch_available(self) -> bool:
        client: WebFetchClientProtocol | None = self._context.get("web_fetch_client")
        return bool(client is not None and client.enabled)

    def _is_search_available(self) -> bool:
        client: WebSearchClientProtocol | None = self._context.get("web_search_client")
        return bool(client is not None and client.enabled)

    async def get_tools(self) -> dict[str, ToolDescriptor]:
        all_tools = await super().get_tools()
        available: dict[str, ToolDescriptor] = {}
        if "web_fetch" in all_tools and self._is_fetch_available():
            available["web_fetch"] = all_tools["web_fetch"]
        if "web_search" in all_tools and self._is_search_available():
            available["web_search"] = all_tools["web_search"]
        return available

    def health(self) -> dict[str, Any]:
        fetch_available = self._is_fetch_available()
        search_available = self._is_search_available()
        return {
            **super().health(),
            "available": fetch_available or search_available,
            "fetch_available": fetch_available,
            "search_available": search_available,
        }


class WebToolsPlugin(Plugin):
    """Standalone optional plugin contributing ``web_fetch`` and ``web_search``."""

    info = PluginInfo(
        name="web_tools",
        version="1.0.0",
        description="Search the web and fetch single http(s) pages through the DeepSeek Search & Fetch APIs.",
    )
    config_model = WebToolsPluginConfig

    def __init__(
        self,
        *,
        fetch_client: WebFetchClientProtocol | None = None,
        search_client: WebSearchClientProtocol | None = None,
        fetch_enabled: bool = True,
        search_enabled: bool = True,
    ) -> None:
        self._fetch_client = fetch_client
        self._search_client = search_client
        self._fetch_enabled = fetch_enabled
        self._search_enabled = search_enabled

    def tools(self, config: WebToolsPluginConfig) -> WebToolsProvider:
        services: dict[str, Any] = {}
        if self._fetch_enabled and config.fetch_enabled:
            services["web_fetch_client"] = self._fetch_client or WebFetchClient(
                config.to_web_fetch_config()
            )
        else:
            services["web_fetch_client"] = None
        if self._search_enabled and config.search_enabled:
            services["web_search_client"] = self._search_client or WebSearchClient(
                config.to_web_search_config()
            )
        else:
            services["web_search_client"] = None
        return WebToolsProvider(
            specs=[web_fetch_tool_spec(), web_search_tool_spec()],
            services=services,
        )


__all__ = [
    "WebToolsPlugin",
    "WebToolsPluginConfig",
    "WebToolsProvider",
]
