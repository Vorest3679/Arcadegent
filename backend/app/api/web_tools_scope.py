"""Shared per-run ``tool_run_scope`` builders for HTTP chat endpoints.

Centralizes rate-limit checking and per-run ``GuardedWebFetchClient`` /
``GuardedWebSearchClient`` construction so ``/api/chat`` and ``/api/v1/chat``
read one container-merged ``WebToolsPluginConfig`` without duplicating
configuration fallbacks or limiter closures.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.agent.tools.permission import is_tool_disabled
from app.agent.tools.spec import tool_run_scope
from app.core.container import AppContainer
from app.domain.web_tools.tools import (
    GuardedWebFetchClient,
    GuardedWebSearchClient,
    RateLimitCheck,
    WebFetchClient,
    WebSearchClient,
)
from app.services.security.public_api_auth import DEEPSEEK_PUBLIC_BASE_URL, ApiKeyLease
from app.services.security.rate_limit import RateLimitExceeded, SlidingWindowRateLimiter


def make_rate_limit_check(limiter: SlidingWindowRateLimiter) -> RateLimitCheck:
    """Adapt a ``SlidingWindowRateLimiter`` to the web-tools ``RateLimitCheck`` callback."""

    def _check(key: str) -> int | None:
        try:
            limiter.acquire(key)
        except RateLimitExceeded as exc:
            return exc.retry_after
        return None

    return _check


def chat_tool_scope(
    container: AppContainer,
    *,
    client_id: str,
    disabled_tools: Sequence[str],
):
    """Bind request-level ``disabled_tools`` and host web-tool guards for ``/api/chat*``."""
    disabled = frozenset(disabled_tools)
    services: dict[str, object] = {}
    wt_config = container.web_tools_config

    fetch_client = container.web_fetch_client
    if (
        fetch_client is not None
        and fetch_client.enabled
        and not is_tool_disabled("web_fetch", disabled)
    ):
        services["web_fetch_client"] = GuardedWebFetchClient(
            fetch_client,
            max_calls=wt_config.max_calls_per_run,
            rate_limit_check=make_rate_limit_check(container.web_fetch_rate_limiter),
            rate_limit_key=client_id,
        )

    search_client = container.web_search_client
    if (
        search_client is not None
        and search_client.enabled
        and not is_tool_disabled("web_search", disabled)
    ):
        services["web_search_client"] = GuardedWebSearchClient(
            search_client,
            max_calls=wt_config.search_max_calls_per_run,
            rate_limit_check=make_rate_limit_check(container.web_search_rate_limiter),
            rate_limit_key=client_id,
            default_count=wt_config.search_default_count,
            max_count=wt_config.search_max_count,
        )

    return tool_run_scope(services=services or None, disabled_tools=disabled)


def public_tool_scope(
    container: AppContainer,
    *,
    principal: str,
    lease: ApiKeyLease,
    disabled_tools: Sequence[str],
):
    """Apply caller ``disabled_tools`` and isolate web tools to the caller's BYOK lease."""
    disabled = frozenset(disabled_tools)
    plugin_installed = "web_tools" in container.plugin_set.tool_providers
    wt_config = container.web_tools_config
    services: dict[str, object] = {
        "web_fetch_client": None,
        "web_search_client": None,
    }
    if not plugin_installed:
        return tool_run_scope(services=services, disabled_tools=disabled)

    if wt_config.fetch_enabled and not is_tool_disabled("web_fetch", disabled):
        byok_fetch = WebFetchClient(
            wt_config.to_web_fetch_config(
                api_key_override="",
                base_url_override=DEEPSEEK_PUBLIC_BASE_URL,
            ),
            api_key_provider=lease.get_secret_or_none,
            pool_connections=False,
        )
        services["web_fetch_client"] = GuardedWebFetchClient(
            byok_fetch,
            max_calls=wt_config.max_calls_per_run,
            rate_limit_check=make_rate_limit_check(container.web_fetch_rate_limiter),
            rate_limit_key=principal,
        )

    if wt_config.search_enabled and not is_tool_disabled("web_search", disabled):
        byok_search = WebSearchClient(
            wt_config.to_web_search_config(
                api_key_override="",
                base_url_override=DEEPSEEK_PUBLIC_BASE_URL,
            ),
            api_key_provider=lease.get_secret_or_none,
            pool_connections=False,
        )
        services["web_search_client"] = GuardedWebSearchClient(
            byok_search,
            max_calls=wt_config.search_max_calls_per_run,
            rate_limit_check=make_rate_limit_check(container.web_search_rate_limiter),
            rate_limit_key=principal,
            default_count=wt_config.search_default_count,
            max_count=wt_config.search_max_count,
        )

    return tool_run_scope(services=services, disabled_tools=disabled)


__all__ = [
    "chat_tool_scope",
    "make_rate_limit_check",
    "public_tool_scope",
]
