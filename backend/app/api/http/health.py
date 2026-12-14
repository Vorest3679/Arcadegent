"""HTTP API layer: health and readiness endpoint."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import get_container
from app.core.arcade_wiring import arcade_mcp_health
from app.core.container import AppContainer
from app.infra.observability.logger import get_logger

router = APIRouter(tags=["health"])
logger = get_logger(__name__)


def _session_store_health(container: AppContainer) -> dict[str, Any]:
    backend = container.session_storage_backend
    try:
        payload = dict(container.session_store.health())
    except Exception as exc:
        logger.warning("Session store health check failed: %s", type(exc).__name__)
        return {
            "backend": backend,
            "persistent": backend != "memory",
            "ephemeral": backend == "memory",
            "reachable": False,
        }
    resolved_backend = str(payload.get("backend") or backend)
    payload.setdefault("backend", resolved_backend)
    payload.setdefault("persistent", resolved_backend != "memory")
    payload.setdefault("ephemeral", resolved_backend == "memory")
    return payload


@router.get("/health")
def health(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    return {
        "status": "ok",
        "store": container.store.health(),
        "session_store": _session_store_health(container),
        "env": container.settings.env,
        "tool_providers": container.tool_registry.provider_health(),
        "plugins": container.plugin_set.health(),
        "mcp": arcade_mcp_health(container.tool_registry.mcp_health()),
    }
