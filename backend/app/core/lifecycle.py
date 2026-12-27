"""Lifecycle hooks for startup diagnostics and graceful shutdown."""

from __future__ import annotations

import asyncio
import signal
import threading
from types import FrameType

from app.core.container import AppContainer
from app.infra.observability.logger import get_logger

logger = get_logger(__name__)

# Keep below the server's graceful-shutdown timeout so drain can finish first.
SHUTDOWN_DRAIN_SECONDS = 10.0
_SHUTDOWN_SIGNALS = (signal.SIGINT, signal.SIGTERM)


async def _check_store_health(container: AppContainer) -> dict[str, object] | None:
    ahealth = getattr(container.store, "ahealth", None)
    try:
        if callable(ahealth):
            stats = await ahealth()
        else:
            stats = await asyncio.to_thread(container.store.health)
    except Exception as exc:
        logger.warning(
            "Data store health check failed during startup (continuing in degraded mode): error_type=%s",
            type(exc).__name__,
        )
        return None
    return stats if isinstance(stats, dict) else None


async def on_startup(container: AppContainer) -> None:
    stats = await _check_store_health(container)
    await container.tool_registry.refresh_tools()
    try:
        await container.react_runtime.refresh_model_metadata()
    except Exception as exc:
        logger.warning("LLM model metadata warmup failed: error_type=%s", type(exc).__name__)
    providers = container.tool_registry.provider_health()
    if stats is not None:
        counts = {}
        for key in ("total_lines", "loaded_rows", "bad_lines"):
            value = stats.get(key)
            if type(value) is int:
                counts[key] = value
        logger.info("Data store loaded: counts=%s", counts)
    session_backend = getattr(container, "session_storage_backend", None)
    if session_backend == "memory":
        logger.warning(
            "Session storage is running in memory mode (ephemeral): "
            "chat sessions will be lost when the backend restarts. "
            "Configure SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY or set "
            "SESSION_STORAGE=supabase for persistence."
        )
    elif isinstance(session_backend, str) and session_backend:
        logger.info("Session storage configured: backend=%s", session_backend)
    logger.info("Tool provider status: provider_count=%s", len(providers))
    install_shutdown_drain(container)


def install_shutdown_drain(container: AppContainer) -> None:
    """Start draining runs as soon as a shutdown signal arrives.

    Uvicorn waits for open connections before running the lifespan shutdown,
    and an SSE connection stays open until its run is sealed. Draining on the
    signal itself cancels and seals active runs, so their streams end and the
    server can proceed. The server's own handler is called afterwards and
    restored by the server when it exits.
    """
    if threading.current_thread() is not threading.main_thread():
        return
    loop = asyncio.get_running_loop()

    def start_drain() -> None:
        logger.info("Shutdown signal received: draining active runs.")
        container.run_manager.start_drain(SHUTDOWN_DRAIN_SECONDS)

    for sig in _SHUTDOWN_SIGNALS:
        previous = signal.getsignal(sig)
        if not callable(previous):
            continue

        def handler(signum: int, frame: FrameType | None, previous=previous) -> None:
            loop.call_soon_threadsafe(start_drain)
            previous(signum, frame)

        signal.signal(sig, handler)


async def on_shutdown(container: AppContainer) -> None:
    # Stop accepting runs and let active ones record their cancelled state
    # before the process releases its resources; reuses a signal-started drain.
    unfinished = await container.run_manager.start_drain(SHUTDOWN_DRAIN_SECONDS)
    if container.web_fetch_client is not None:
        await container.web_fetch_client.aclose()
    if container.web_search_client is not None:
        await container.web_search_client.aclose()
    for resource in (
        container.store,
        container.session_store,
        container.legacy_session_store,
    ):
        aclose = getattr(resource, "aclose", None)
        if callable(aclose):
            await aclose()
    logger.info("Arcadegent agent shutdown complete. unfinished_runs=%s", unfinished)
