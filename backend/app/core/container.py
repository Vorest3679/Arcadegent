"""Composition layer: build and hold long-lived service objects for dependency injection."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from app.agent.llm.provider_adapter import ProviderAdapter
from app.agent.plugins import PluginConfig, PluginSet, resolve_plugin_resources
from app.agent.runtime.react_runtime import ReactRuntime
from app.agent.skills.registry import SkillRegistry
from app.agent.tools.mcp_gateway import MCPToolGateway
from app.agent.tools.registry import ToolRegistry
from app.agent_host.llm import resolve_llm_config
from app.api.client_identity import ClientIdentityManager
from app.core.config import Settings
from app.core.runtime_wiring import (
    PLUGIN_TYPES,
    REQUIRED_PLUGINS,
    TRUSTED_PLUGINS,
    build_runtime_services,
)
from app.core.storage_wiring import build_session_repository, build_storage_services
from app.domain.arcade.replies import ArcadeSessionDisplay
from app.domain.web_tools.plugin import WebToolsPluginConfig
from app.domain.web_tools.tools import WebFetchClient, WebSearchClient
from app.infra.db.protocols import ArcadeRepository, SessionStateRepository
from app.infra.llm.policies import resolve_provider_policy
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


# Kept as module attributes so integration tests can patch them on ``app.core.container``.
_build_session_repository = build_session_repository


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

    Detailed subsystem wiring lives in ``storage_wiring``, ``arcade_wiring``,
    and ``runtime_wiring``; this function connects those layers and builds
    HTTP-facing services, rate limiters, and SSE guards.
    """
    run_log = RunLog(max_events_per_run=settings.replay_buffer_size)
    run_manager = RunManager(log=run_log)
    storage = build_storage_services(
        settings,
        run_manager=run_manager,
        session_store=session_store,
        legacy_session_store=legacy_session_store,
        session_store_factory=_build_session_repository,
    )
    base_llm_config = resolve_llm_config(settings)
    resolved_provider_adapter = (
        provider_adapter
        if provider_adapter is not None
        else ProviderAdapter(
            base_llm_config,
            policy=resolve_provider_policy(
                base_llm_config,
                session_secret=settings.session_token_secret,
            ),
        )
    )
    runtime = build_runtime_services(
        settings,
        store=storage.store,
        session_store=storage.session_store,
        provider_adapter=resolved_provider_adapter,
        mcp_tool_gateway=mcp_tool_gateway,
        arcade_payload_mapper=arcade_payload_mapper,
        plugin_configs=plugin_configs,
        plugin_resource_resolver=resolve_plugin_resources,
    )
    chat_session_detail = ChatSessionDetailService(
        display_source=ArcadeSessionDisplay(artifact_sink=runtime.artifact_sink),
        payload_mapper=runtime.arcade.payload_mapper,
    )
    chat_runs = ChatRunService(
        runtime=runtime.react_runtime,
        runs=run_manager,
        session_store=storage.session_store,
        session_detail=chat_session_detail,
    )
    speech_asr = DeepSeekAsrClient(
        AsrConfig(
            api_key=settings.asr_api_key if settings.asr_enabled else "",
            base_url=settings.asr_base_url,
            timeout_seconds=settings.asr_timeout_seconds,
        )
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
        session_store=storage.session_store,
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
        store=storage.store,
        run_log=run_log,
        run_manager=run_manager,
        session_store=storage.session_store,
        reverse_geocoder=runtime.arcade.reverse_geocoder,
        arcade_geo_resolver=runtime.arcade.geo_resolver,
        arcade_payload_mapper=runtime.arcade.payload_mapper,
        chat_session_detail=chat_session_detail,
        tool_registry=runtime.tool_registry,
        skill_registry=runtime.skill_registry,
        plugin_set=runtime.plugin_set,
        react_runtime=runtime.react_runtime,
        chat_runs=chat_runs,
        speech_asr=speech_asr,
        public_api_auth=public_api_auth,
        public_chat_service=public_chat_service,
        web_fetch_client=runtime.web_fetch_client,
        web_search_client=runtime.web_search_client,
        web_tools_config=runtime.web_tools_config,
        client_identity=storage.client_identity,
        session_storage_backend=storage.session_storage_backend,
        legacy_session_store=storage.legacy_session_store,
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
        web_fetch_rate_limiter=SlidingWindowRateLimiter(
            limit=runtime.web_tools_config.requests_per_minute,
            detail="网页抓取请求过于频繁，请稍后再试。",
        ),
        web_search_rate_limiter=SlidingWindowRateLimiter(
            limit=runtime.web_tools_config.search_requests_per_minute,
            detail="网页搜索请求过于频繁，请稍后再试。",
        ),
    )


__all__ = [
    "AppContainer",
    "PLUGIN_TYPES",
    "REQUIRED_PLUGINS",
    "TRUSTED_PLUGINS",
    "build_container",
]
