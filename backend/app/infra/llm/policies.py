"""Generic provider-policy resolution for ``ProviderAdapter``."""

from __future__ import annotations

from app.agent.llm.llm_config import LLMConfig
from app.agent.llm.provider_policy import ProviderPolicy
from app.infra.llm.opencode import OpenCodePolicy, is_opencode_go_url


def resolve_provider_policy(
    config: LLMConfig,
    *,
    session_secret: str | None = None,
) -> ProviderPolicy | None:
    """Select the provider-specific policy matching ``config``, if any.

    Keeps provider detection centralized under ``app.infra.llm`` so composition
    layers (such as ``app.core.container``) do not import vendor modules directly.
    """
    if is_opencode_go_url(config.base_url):
        return OpenCodePolicy(secret=session_secret)
    return None


__all__ = ["resolve_provider_policy"]
