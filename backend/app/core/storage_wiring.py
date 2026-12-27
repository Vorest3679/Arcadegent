"""Storage and client-identity wiring built once from runtime settings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.api.client_identity import ClientIdentityManager, load_or_create_local_secret
from app.core.config import Settings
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
from app.session.runs import RunManager


@dataclass(frozen=True)
class StorageServices:
    """Resolved catalog store, session stores, and signed client identity manager."""

    store: ArcadeRepository
    session_store: SessionStateRepository
    session_storage_backend: str
    legacy_session_store: SessionStateRepository | None
    client_identity: ClientIdentityManager


def build_arcade_repository(settings: Settings) -> ArcadeRepository:
    """Construct the configured arcade catalog repository (JSONL or Supabase)."""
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
            region_cache_ttl_seconds=settings.supabase_region_cache_ttl_seconds,
            region_cache_stale_seconds=settings.supabase_region_cache_stale_seconds,
            shop_list_cache_ttl_seconds=settings.supabase_shop_list_cache_ttl_seconds,
            shop_detail_cache_ttl_seconds=settings.supabase_shop_detail_cache_ttl_seconds,
            shop_cache_stale_seconds=settings.supabase_shop_cache_stale_seconds,
        )
    )


def build_session_repository(settings: Settings) -> SessionStateRepository:
    """Construct the configured session repository (memory, client-scoped, or Supabase)."""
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


def build_storage_services(
    settings: Settings,
    *,
    run_manager: RunManager,
    session_store: SessionStateRepository | None = None,
    legacy_session_store: SessionStateRepository | None = None,
    session_store_factory: Callable[[Settings], SessionStateRepository] = build_session_repository,
) -> StorageServices:
    """Assemble catalog/session repositories, legacy fallback, and client identity."""
    store = build_arcade_repository(settings)
    resolved_session_store = (
        session_store if session_store is not None else session_store_factory(settings)
    )
    if isinstance(resolved_session_store, SupabaseSessionStateRepository):
        session_storage_backend = "supabase"
    elif isinstance(resolved_session_store, RunScopedSessionStore):
        session_storage_backend = "client"
        resolved_session_store.set_on_checkpoint_removed(run_manager.schedule_forget_run)
    else:
        session_storage_backend = "memory"

    resolved_legacy_store = legacy_session_store
    if (
        resolved_legacy_store is None
        and session_storage_backend == "client"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        resolved_legacy_store = build_supabase_session_repository(
            SupabaseRepositoryConfig(
                url=settings.supabase_url,
                key=settings.supabase_service_role_key,
                timeout_seconds=settings.supabase_timeout_seconds,
            )
        )

    env_name = settings.env.strip().lower()
    is_local_env = env_name in {"dev", "development", "local", "test"}
    if (
        settings.public_api_enabled
        and not settings.public_api_principal_pepper.strip()
        and not is_local_env
    ):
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
            session_storage_backend == "supabase" or resolved_legacy_store is not None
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
    return StorageServices(
        store=store,
        session_store=resolved_session_store,
        session_storage_backend=session_storage_backend,
        legacy_session_store=resolved_legacy_store,
        client_identity=client_identity,
    )


__all__ = [
    "StorageServices",
    "build_arcade_repository",
    "build_session_repository",
    "build_storage_services",
]
