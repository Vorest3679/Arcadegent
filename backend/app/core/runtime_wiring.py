"""Agent runtime, plugin installation, and web-tools wiring built once from settings."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from app.agent.artifacts.sink import ArtifactSink
from app.agent.context.assembler import ContextAssembler
from app.agent.llm.provider_adapter import ProviderAdapter
from app.agent.plugins import (
    CoreConfig,
    CorePlugin,
    Plugin,
    PluginConfig,
    PluginSet,
    build_plugin_mcp_servers,
    collect_mcp_normalizers,
    collect_mcp_selectors,
    collect_skill_roots,
    install_configured,
    load_plugin_configs,
    require_enabled_plugins,
    resolve_plugin_resources,
)
from app.agent.runtime.react_runtime import ReactRuntime
from app.agent.skills.config import SkillConfig
from app.agent.skills.registry import SkillRegistry
from app.agent.subagents.subagent_builder import SubAgentBuilder
from app.agent.tools.local import LocalToolProvider
from app.agent.tools.mcp_gateway import MCPToolGateway
from app.agent.tools.permission import ToolPermissionChecker
from app.agent.tools.registry import ToolRegistry
from app.core.arcade_wiring import ArcadeServices, build_arcade_services
from app.core.config import Settings
from app.domain.arcade.plugin import ArcadeConfig, ArcadePlugin
from app.domain.web_tools.plugin import WebToolsPlugin, WebToolsPluginConfig
from app.domain.web_tools.tools import WebFetchClient, WebSearchClient
from app.infra.db.protocols import ArcadeRepository, SessionStateRepository
from app.services.arcade.arcade_payload_mapper import ArcadePayloadMapper

# Host decisions ``plugins.yaml`` cannot change. Both plugins are required while
# the agent definitions use ``invoke_worker`` and the arcade tools; ``core`` is
# the only plugin trusted with reserved capabilities. The class table is also
# the host whitelist: plugins.yaml may only name these plugins.
PLUGIN_TYPES: dict[str, type[Plugin]] = {
    "core": CorePlugin,
    "arcade": ArcadePlugin,
    "web_tools": WebToolsPlugin,
}
REQUIRED_PLUGINS = ("core", "arcade")
TRUSTED_PLUGINS = frozenset({"core"})


@dataclass(frozen=True)
class RuntimeServices:
    """Resolved plugins, tool/skill registries, web tools, and ReAct runtime."""

    arcade: ArcadeServices
    artifact_sink: ArtifactSink
    skill_registry: SkillRegistry
    plugin_set: PluginSet
    tool_registry: ToolRegistry
    react_runtime: ReactRuntime
    web_fetch_client: WebFetchClient | None
    web_search_client: WebSearchClient | None
    web_tools_config: WebToolsPluginConfig


def _resolve_plugin_configs(
    settings: Settings,
    overrides: Mapping[str, PluginConfig] | None,
) -> dict[str, PluginConfig]:
    if overrides is not None:
        return dict(overrides)
    return load_plugin_configs(
        settings.agent_plugins_file,
        plugins=PLUGIN_TYPES,
        environ=os.environ,
    )


def _default_web_tools_config(settings: Settings) -> WebToolsPluginConfig:
    return WebToolsPluginConfig(
        base_url=settings.web_fetch_base_url,
        timeout_seconds=settings.web_fetch_timeout_seconds,
        fetch_enabled=False,
        max_content_chars=settings.web_fetch_max_content_chars,
        max_title_chars=settings.web_fetch_max_title_chars,
        max_response_bytes=settings.web_fetch_max_response_bytes,
        requests_per_minute=settings.web_fetch_requests_per_minute,
        max_calls_per_run=settings.web_fetch_max_calls_per_run,
        search_enabled=False,
        search_base_url=settings.web_search_base_url,
        search_timeout_seconds=settings.web_search_timeout_seconds,
        search_default_count=settings.web_search_default_count,
        search_max_count=settings.web_search_max_count,
        search_max_summary_chars=settings.web_search_max_summary_chars,
        search_max_response_bytes=settings.web_search_max_response_bytes,
        search_requests_per_minute=settings.web_search_requests_per_minute,
        search_max_calls_per_run=settings.web_search_max_calls_per_run,
    )


def _build_web_tools(
    settings: Settings,
    configs: Mapping[str, PluginConfig],
) -> tuple[WebToolsPluginConfig, WebFetchClient | None, WebSearchClient | None, WebToolsPlugin | None]:
    if "web_tools" not in configs:
        return _default_web_tools_config(settings), None, None, None

    wt_config = cast(WebToolsPluginConfig, configs["web_tools"])
    fetch_active = settings.web_fetch_enabled and wt_config.fetch_enabled
    search_active = settings.web_search_enabled and wt_config.search_enabled
    resolved_config = wt_config.model_copy(
        update={"fetch_enabled": fetch_active, "search_enabled": search_active}
    )
    # Merge host DeepSeek key fallback once at composition time.
    resolved_fetch_key = (
        wt_config.api_key.get_secret_value().strip() or settings.web_fetch_api_key
    )
    resolved_search_key = (
        wt_config.search_api_key.get_secret_value().strip()
        or settings.web_search_api_key
        or ("" if wt_config.search_base_url else resolved_fetch_key)
    )
    web_fetch_client = (
        WebFetchClient(resolved_config.to_web_fetch_config(api_key_override=resolved_fetch_key))
        if fetch_active
        else None
    )
    web_search_client = (
        WebSearchClient(resolved_config.to_web_search_config(api_key_override=resolved_search_key))
        if search_active
        else None
    )
    plugin = WebToolsPlugin(
        fetch_client=web_fetch_client,
        search_client=web_search_client,
        fetch_enabled=fetch_active,
        search_enabled=search_active,
    )
    return resolved_config, web_fetch_client, web_search_client, plugin


def build_runtime_services(
    settings: Settings,
    *,
    store: ArcadeRepository,
    session_store: SessionStateRepository,
    provider_adapter: ProviderAdapter,
    mcp_tool_gateway: MCPToolGateway | None = None,
    arcade_payload_mapper: ArcadePayloadMapper | None = None,
    plugin_configs: Mapping[str, PluginConfig] | None = None,
    plugin_resource_resolver: Callable[
        [Mapping[str, type[Plugin]], Mapping[str, PluginConfig]], Any
    ] = resolve_plugin_resources,
) -> RuntimeServices:
    """Install configured plugins and assemble the ReAct runtime stack."""
    configs = _resolve_plugin_configs(settings, plugin_configs)
    if not settings.web_fetch_enabled and not settings.web_search_enabled:
        configs.pop("web_tools", None)
    require_enabled_plugins(configs, REQUIRED_PLUGINS)

    arcade_config = cast(ArcadeConfig, configs["arcade"])
    arcade = build_arcade_services(
        settings,
        payload_mapper=arcade_payload_mapper,
        global_map_overrides=arcade_config.global_map.explicit_overrides(),
    )
    resources = plugin_resource_resolver(PLUGIN_TYPES, configs)
    core_config = cast(CoreConfig, configs["core"])
    skill_registry = SkillRegistry(
        SkillConfig(
            roots=list(collect_skill_roots(resources)),
            **core_config.skills.model_dump(),
        )
    )
    gateway = (
        mcp_tool_gateway
        if mcp_tool_gateway is not None
        else MCPToolGateway(
            servers=build_plugin_mcp_servers(
                configs,
                resources,
                default_timeout_seconds=settings.mcp_default_timeout_seconds,
                trusted=TRUSTED_PLUGINS,
                allow_untrusted_stdio=settings.mcp_allow_untrusted_stdio,
            ),
            selectors=collect_mcp_selectors(resources),
            normalizers=collect_mcp_normalizers(resources),
        )
    )

    artifact_sink = ArtifactSink()
    web_tools_config, web_fetch_client, web_search_client, web_tools_plugin = _build_web_tools(
        settings, configs
    )
    plugins: dict[str, Plugin] = {
        "core": CorePlugin(skill_registry=skill_registry),
        "arcade": ArcadePlugin(
            store=store,
            payload_mapper=arcade.payload_mapper,
            artifact_sink=artifact_sink,
            mcp_tool_gateway=gateway,
            global_map_config=arcade.global_map,
        ),
    }
    if web_tools_plugin is not None:
        plugins["web_tools"] = web_tools_plugin

    plugin_set = install_configured(
        plugins,
        configs,
        trusted=TRUSTED_PLUGINS,
        required=REQUIRED_PLUGINS,
    )
    roster = plugin_set.agents
    subagent_builder = SubAgentBuilder(roster.agents, aliases=roster.aliases)
    context_builder = ContextAssembler(
        prompt_loader=plugin_set.prompt_loader(),
        skill_registry=skill_registry,
        history_turn_limit=settings.agent_context_window,
    )
    tool_registry = ToolRegistry(
        providers={"mcp": gateway, **plugin_set.tool_providers},
        permission_checker=ToolPermissionChecker(),
        strict_schema=True,
        # The runtime catalog is the only target of add/update/delete; runtime
        # writes to plugin providers are locked at installation.
        local_provider=LocalToolProvider(),
    )
    react_runtime = ReactRuntime(
        context_builder=context_builder,
        subagent_builder=subagent_builder,
        tool_registry=tool_registry,
        provider_adapter=provider_adapter,
        session_store=session_store,
        worker_max_steps=settings.agent_worker_max_steps,
        step_timeout_seconds=settings.agent_step_timeout_seconds,
        max_consecutive_same_tool_calls=settings.agent_max_consecutive_same_tool_calls,
        context_window_tokens=settings.llm_context_window_tokens,
        compaction_threshold=settings.agent_compaction_threshold,
        skill_registry=skill_registry,
        domain=plugin_set.domain,
        artifacts=artifact_sink,
    )
    return RuntimeServices(
        arcade=arcade,
        artifact_sink=artifact_sink,
        skill_registry=skill_registry,
        plugin_set=plugin_set,
        tool_registry=tool_registry,
        react_runtime=react_runtime,
        web_fetch_client=web_fetch_client,
        web_search_client=web_search_client,
        web_tools_config=web_tools_config,
    )


__all__ = [
    "PLUGIN_TYPES",
    "REQUIRED_PLUGINS",
    "TRUSTED_PLUGINS",
    "RuntimeServices",
    "build_runtime_services",
]
