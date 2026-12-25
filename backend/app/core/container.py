"""Composition layer: build and hold long-lived service objects for dependency injection."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import cast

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
from app.agent_host.llm import resolve_llm_config
from app.api.client_identity import ClientIdentityManager, load_or_create_local_secret
from app.core.arcade_wiring import build_arcade_services
from app.core.config import Settings
from app.domain.arcade.plugin import ArcadeConfig, ArcadePlugin
from app.domain.arcade.replies import ArcadeSessionDisplay
from app.domain.web_tools.plugin import WebToolsPlugin, WebToolsPluginConfig
from app.domain.web_tools.tools import WebFetchClient, WebSearchClient
from app.infra.db.local import (
    InMemorySessionStateRepository,
    LocalArcadeStore,
    RunScopedSessionStore,
)
from app.infra.db.online import (
    SupabaseArcadeRepository,
    SupabaseRepositoryConfig,
    SupabaseSessionStateRepository,
    build_supabase_session_repository,
)
from app.infra.db.protocols import ArcadeRepository, SessionStateRepository
from app.services.arcade.arcade_geo_resolver import ArcadeGeoResolver
from app.services.arcade.arcade_payload_mapper import ArcadePayloadMapper
from app.services.chat.chat_rate_limit import ChatRateLimiter
from app.services.chat.chat_run_service import ChatRunService
from app.services.chat.chat_session_detail import ChatSessionDetailService
from app.services.chat.public_chat_service import ProviderFactory, PublicChatService
from app.services.geo.global_reverse_geocoder import CompositeReverseGeocoder
from app.services.security.public_api_auth import PreflightFn, PublicApiAuthService
from app.services.security.rate_limit import SSEConnectionGuard, SlidingWindowRateLimiter
from app.services.speech.asr_client import AsrConfig, DeepSeekAsrClient
from app.services.speech.rate_limit import SpeechRateLimiter
from app.session.run_log import RunLog
from app.session.runs import RunManager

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


@dataclass
class AppContainer:
    """Container object attached to FastAPI app state."""

    settings: Settings
    store: ArcadeRepository
    run_log: RunLog
    run_manager: RunManager
    session_store: SessionStateRepository
    reverse_geocoder: CompositeReverseGeocoder
    arcade_geo_resolver: ArcadeGeoResolver
    arcade_payload_mapper: ArcadePayloadMapper
    chat_session_detail: ChatSessionDetailService
    tool_registry: ToolRegistry
    skill_registry: SkillRegistry
    plugin_set: PluginSet
    react_runtime: ReactRuntime
    chat_runs: ChatRunService
    speech_asr: DeepSeekAsrClient
    public_api_auth: PublicApiAuthService
    public_chat_service: PublicChatService
    web_fetch_client: WebFetchClient | None = None
    web_search_client: WebSearchClient | None = None
    web_tools_config: WebToolsPluginConfig = field(default_factory=WebToolsPluginConfig)
    client_identity: ClientIdentityManager = field(default_factory=ClientIdentityManager)
    session_storage_backend: str = "supabase"
    legacy_session_store: SessionStateRepository | None = None
    chat_rate_limiter: ChatRateLimiter = field(default_factory=ChatRateLimiter)
    speech_rate_limiter: SpeechRateLimiter = field(default_factory=SpeechRateLimiter)
    reverse_geocode_rate_limiter: SlidingWindowRateLimiter = field(
        default_factory=lambda: SlidingWindowRateLimiter(
            limit=30, detail="定位解析过于频繁，请稍后再试。"
        )
    )
    arcade_list_rate_limiter: SlidingWindowRateLimiter = field(
        default_factory=lambda: SlidingWindowRateLimiter(
            limit=120, detail="查询过于频繁，请稍后再试。"
        )
    )
    identity_rate_limiter: SlidingWindowRateLimiter = field(
        default_factory=lambda: SlidingWindowRateLimiter(
            limit=30, detail="会话初始化过于频繁，请稍后再试。"
        )
    )
    session_api_rate_limiter: SlidingWindowRateLimiter = field(
        default_factory=lambda: SlidingWindowRateLimiter(
            limit=180, detail="会话请求过于频繁，请稍后再试。"
        )
    )
    public_api_principal_rate_limiter: SlidingWindowRateLimiter = field(
        default_factory=lambda: SlidingWindowRateLimiter(
            limit=60, detail="对外 Chat API 请求过于频繁，请稍后重试。"
        )
    )
    public_api_ip_rate_limiter: SlidingWindowRateLimiter = field(
        default_factory=lambda: SlidingWindowRateLimiter(
            limit=60, detail="对外 Chat API 请求过于频繁，请稍后重试。"
        )
    )
    sse_guard: SSEConnectionGuard = field(default_factory=SSEConnectionGuard)
    public_api_sse_guard: SSEConnectionGuard = field(default_factory=SSEConnectionGuard)
    web_fetch_rate_limiter: SlidingWindowRateLimiter = field(
        default_factory=lambda: SlidingWindowRateLimiter(
            limit=20, detail="网页抓取请求过于频繁，请稍后再试。"
        )
    )
    web_search_rate_limiter: SlidingWindowRateLimiter = field(
        default_factory=lambda: SlidingWindowRateLimiter(
            limit=20, detail="网页搜索请求过于频繁，请稍后再试。"
        )
    )


def build_container(
    settings: Settings,
    *,
    plugin_configs: Mapping[str, PluginConfig] | None = None,
    session_store: SessionStateRepository | None = None,
    legacy_session_store: SessionStateRepository | None = None,
    provider_adapter: ProviderAdapter | None = None,
    mcp_tool_gateway: MCPToolGateway | None = None,
    arcade_payload_mapper: ArcadePayloadMapper | None = None,
    public_api_preflight_fn: PreflightFn | None = None,
    public_api_provider_factory: ProviderFactory | None = None,
) -> AppContainer:
    """Construct runtime dependencies in one place.

    Plugins are resolved from ``settings.agent_plugins_file``; placeholders take
    their values from the process environment, which ``Settings.from_env()`` has
    already filled from the project ``.env``. Tests and evaluation pass
    ``plugin_configs`` instead (enabled plugins' configs in install order) so
    production configuration is never read.

    Resource declarations are read before plugin instances are built, because
    the skill registry and MCP gateway depend on them. The resulting
    ``PluginSet`` then provides hooks, tools and agent definitions to the
    runtime.
    """
    store = _build_arcade_repository(settings)
    run_log = RunLog(max_events_per_run=settings.replay_buffer_size)
    run_manager = RunManager(log=run_log)
    base_llm_config = resolve_llm_config(settings)
    provider_adapter = provider_adapter if provider_adapter is not None else ProviderAdapter(base_llm_config)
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

    resources = resolve_plugin_resources(PLUGIN_TYPES, configs)
    core_config = cast(CoreConfig, configs["core"])
    skill_registry = SkillRegistry(
        SkillConfig(
            roots=list(collect_skill_roots(resources)),
            **core_config.skills.model_dump(),
        )
    )
    if mcp_tool_gateway is None:
        mcp_tool_gateway = MCPToolGateway(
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
    session_store = session_store if session_store is not None else _build_session_repository(settings)
    if isinstance(session_store, SupabaseSessionStateRepository):
        session_storage_backend = "supabase"
    elif isinstance(session_store, RunScopedSessionStore):
        session_storage_backend = "client"
        session_store.set_on_checkpoint_removed(run_manager.schedule_forget_run)
    else:
        session_storage_backend = "memory"
    if (
        legacy_session_store is None
        and session_storage_backend == "client"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        legacy_session_store = build_supabase_session_repository(
            SupabaseRepositoryConfig(
                url=settings.supabase_url,
                key=settings.supabase_service_role_key,
                timeout_seconds=settings.supabase_timeout_seconds,
            )
        )
    artifact_sink = ArtifactSink()
    web_fetch_client: WebFetchClient | None = None
    web_search_client: WebSearchClient | None = None
    # Merge host settings and plugin config once here so API routes read one
    # resolved WebToolsPluginConfig without repeating fallback conditionals.
    web_tools_config = WebToolsPluginConfig(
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
    plugins: dict[str, Plugin] = {
        "core": CorePlugin(skill_registry=skill_registry),
        "arcade": ArcadePlugin(
            store=store,
            payload_mapper=arcade.payload_mapper,
            artifact_sink=artifact_sink,
            mcp_tool_gateway=mcp_tool_gateway,
            global_map_config=arcade.global_map,
        ),
    }
    if "web_tools" in configs:
        wt_config = cast(WebToolsPluginConfig, configs["web_tools"])
        fetch_active = settings.web_fetch_enabled and wt_config.fetch_enabled
        search_active = settings.web_search_enabled and wt_config.search_enabled
        web_tools_config = wt_config.model_copy(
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
        if fetch_active:
            web_fetch_client = WebFetchClient(
                web_tools_config.to_web_fetch_config(api_key_override=resolved_fetch_key)
            )
        if search_active:
            web_search_client = WebSearchClient(
                web_tools_config.to_web_search_config(api_key_override=resolved_search_key)
            )
        plugins["web_tools"] = WebToolsPlugin(
            fetch_client=web_fetch_client,
            search_client=web_search_client,
            fetch_enabled=fetch_active,
            search_enabled=search_active,
        )
    web_fetch_rate_limiter = SlidingWindowRateLimiter(
        limit=web_tools_config.requests_per_minute,
        detail="网页抓取请求过于频繁，请稍后再试。",
    )
    web_search_rate_limiter = SlidingWindowRateLimiter(
        limit=web_tools_config.search_requests_per_minute,
        detail="网页搜索请求过于频繁，请稍后再试。",
    )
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
        providers={"mcp": mcp_tool_gateway, **plugin_set.tool_providers},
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
    chat_session_detail = ChatSessionDetailService(
        display_source=ArcadeSessionDisplay(artifact_sink=artifact_sink),
        payload_mapper=arcade.payload_mapper,
    )
    chat_runs = ChatRunService(
        runtime=react_runtime,
        runs=run_manager,
        session_store=session_store,
        session_detail=chat_session_detail,
    )
    speech_asr = DeepSeekAsrClient(
        AsrConfig(
            api_key=settings.asr_api_key if settings.asr_enabled else "",
            base_url=settings.asr_base_url,
            timeout_seconds=settings.asr_timeout_seconds,
        )
    )
    env_name = settings.env.strip().lower()
    is_local_env = env_name in {"dev", "development", "local", "test"}
    if settings.public_api_enabled and not settings.public_api_principal_pepper.strip() and not is_local_env:
        raise ValueError(
            "public_api_principal_pepper_required: set PUBLIC_API_PRINCIPAL_PEPPER "
            "when PUBLIC_API_ENABLED=true outside dev/test"
        )
    session_token_secret = settings.session_token_secret.strip()
    if not session_token_secret:
        if session_storage_backend == "supabase" and not is_local_env:
            raise ValueError(
                "session_token_secret_required: set SESSION_TOKEN_SECRET "
                "when session storage is persistent outside dev/test"
            )
        if env_name in {"dev", "development", "local"} and (
            session_storage_backend == "supabase" or legacy_session_store is not None
        ):
            # Persist the local dev signing secret whenever Supabase sessions
            # are active or available for one-time legacy import, while keeping
            # pure memory/ephemeral mode free of local secret files.
            session_token_secret = load_or_create_local_secret(
                settings.arcade_geo_cache_path.parent / ".session_token_secret"
            )
    client_identity = ClientIdentityManager(
        secret=session_token_secret,
        secure_cookie=not is_local_env,
    )
    public_api_auth = PublicApiAuthService(
        enabled=settings.public_api_enabled,
        principal_pepper=settings.public_api_principal_pepper,
        preflight_timeout_seconds=settings.public_api_preflight_timeout_seconds,
        preflight_cache_seconds=settings.public_api_preflight_cache_seconds,
        preflight_fn=public_api_preflight_fn,
    )
    public_chat_service = PublicChatService(
        auth=public_api_auth,
        chat_runs=chat_runs,
        runs=run_manager,
        session_store=session_store,
        session_detail=chat_session_detail,
        run_log=run_log,
        base_llm_config=base_llm_config,
        sync_timeout_seconds=settings.public_api_sync_timeout_seconds,
        sse_keepalive_seconds=settings.sse_keepalive_seconds,
        sse_max_replay_events=settings.sse_max_replay_events,
        provider_factory=public_api_provider_factory,
    )
    return AppContainer(
        settings=settings,
        store=store,
        run_log=run_log,
        run_manager=run_manager,
        session_store=session_store,
        reverse_geocoder=arcade.reverse_geocoder,
        arcade_geo_resolver=arcade.geo_resolver,
        arcade_payload_mapper=arcade.payload_mapper,
        chat_session_detail=chat_session_detail,
        tool_registry=tool_registry,
        skill_registry=skill_registry,
        plugin_set=plugin_set,
        react_runtime=react_runtime,
        chat_runs=chat_runs,
        speech_asr=speech_asr,
        public_api_auth=public_api_auth,
        public_chat_service=public_chat_service,
        web_fetch_client=web_fetch_client,
        web_search_client=web_search_client,
        web_tools_config=web_tools_config,
        client_identity=client_identity,
        session_storage_backend=session_storage_backend,
        legacy_session_store=legacy_session_store,
        speech_rate_limiter=SpeechRateLimiter(limit=settings.asr_requests_per_minute),
        reverse_geocode_rate_limiter=SlidingWindowRateLimiter(
            limit=settings.reverse_geocode_requests_per_minute,
            detail="定位解析过于频繁，请稍后再试。",
        ),
        arcade_list_rate_limiter=SlidingWindowRateLimiter(
            limit=settings.arcade_list_requests_per_minute,
            detail="查询过于频繁，请稍后再试。",
        ),
        identity_rate_limiter=SlidingWindowRateLimiter(
            limit=settings.identity_requests_per_minute,
            detail="会话初始化过于频繁，请稍后再试。",
        ),
        session_api_rate_limiter=SlidingWindowRateLimiter(
            limit=settings.session_api_requests_per_minute,
            detail="会话请求过于频繁，请稍后再试。",
        ),
        public_api_principal_rate_limiter=SlidingWindowRateLimiter(
            limit=settings.public_api_requests_per_minute,
            detail="对外 Chat API 请求过于频繁，请稍后重试。",
        ),
        public_api_ip_rate_limiter=SlidingWindowRateLimiter(
            limit=settings.public_api_requests_per_minute,
            detail="对外 Chat API 请求过于频繁，请稍后重试。",
        ),
        sse_guard=SSEConnectionGuard(
            max_per_client=settings.sse_max_connections_per_client,
            max_per_ip=settings.sse_max_connections_per_ip,
            max_total=settings.sse_max_total_connections,
        ),
        public_api_sse_guard=SSEConnectionGuard(
            max_per_client=settings.public_api_max_streams_per_principal,
            max_per_ip=settings.public_api_max_streams_per_ip,
            max_total=settings.sse_max_total_connections,
        ),
        web_fetch_rate_limiter=web_fetch_rate_limiter,
        web_search_rate_limiter=web_search_rate_limiter,
    )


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


def _build_session_repository(settings: Settings) -> SessionStateRepository:
    mode = settings.session_storage
    if mode == "memory":
        return InMemorySessionStateRepository()
    # Both "client" (default) and legacy "auto" keep chat sessions in browser
    # IndexedDB even when Supabase is configured for the arcade catalog.
    if mode in {"client", "auto"}:
        return RunScopedSessionStore(
            checkpoint_ttl_seconds=settings.client_checkpoint_ttl_seconds,
            checkpoint_max_bytes=settings.client_checkpoint_max_bytes,
        )
    has_supabase = bool(settings.supabase_url and settings.supabase_service_role_key)
    if not has_supabase:
        raise ValueError(
            "supabase_session_store_config_required: set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY "
            "when SESSION_STORAGE=supabase (or set SESSION_STORAGE=client/memory)"
        )
    return build_supabase_session_repository(
        SupabaseRepositoryConfig(
            url=settings.supabase_url,
            key=settings.supabase_service_role_key,
            timeout_seconds=settings.supabase_timeout_seconds,
        )
    )


def _build_arcade_repository(settings: Settings) -> ArcadeRepository:
    if settings.arcade_data_source == "jsonl":
        return LocalArcadeStore.from_jsonl(settings.data_jsonl_path)

    key = settings.supabase_anon_key or settings.supabase_service_role_key
    if not settings.supabase_url or not key:
        raise ValueError(
            "supabase_config_required: set SUPABASE_URL and SUPABASE_ANON_KEY "
            "or SUPABASE_SERVICE_ROLE_KEY when ARCADE_DATA_SOURCE=supabase"
        )
    return SupabaseArcadeRepository(
        SupabaseRepositoryConfig(
            url=settings.supabase_url,
            key=key,
            timeout_seconds=settings.supabase_timeout_seconds,
        )
    )
