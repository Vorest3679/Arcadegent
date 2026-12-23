"""HTTP API layer: public liveness probe and restricted internal diagnostics."""

from __future__ import annotations

import hmac
from ipaddress import ip_address
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import get_container
from app.core.arcade_wiring import arcade_mcp_health
from app.core.container import AppContainer
from app.infra.observability.logger import get_logger

router = APIRouter(tags=["health"])
logger = get_logger(__name__)

_LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def _is_direct_loopback(request: Request) -> bool:
    if request.headers.get("x-forwarded-for") or request.headers.get("forwarded"):
        return False
    if request.client is None or not request.client.host:
        return False
    host = request.client.host
    if host in _LOOPBACK_PEERS:
        return True
    try:
        addr = ip_address(host)
        mapped = getattr(addr, "ipv4_mapped", None)
        return (mapped or addr).is_loopback
    except ValueError:
        return False


def _has_valid_internal_token(request: Request, expected: str) -> bool:
    if not expected:
        return False
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return False
    supplied = auth[7:].strip()
    return bool(supplied) and hmac.compare_digest(
        supplied.encode("utf-8"), expected.encode("utf-8")
    )


def _require_internal_access(request: Request, container: AppContainer) -> None:
    token = container.settings.internal_health_token
    if _has_valid_internal_token(request, token):
        return
    if not token and _is_direct_loopback(request):
        return
    raise HTTPException(status_code=404, detail="Not Found")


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
async def health() -> dict[str, str]:
    """Minimal public liveness endpoint; never exposes internal topology or errors."""
    return {"status": "ok"}


@router.get("/internal/health", include_in_schema=False)
def internal_health(
    request: Request,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Detailed diagnostics restricted to direct loopback or configured Bearer token."""
    _require_internal_access(request, container)
    return {
        "status": "ok",
        "store": container.store.health(),
        "session_store": _session_store_health(container),
        "env": container.settings.env,
        "tool_providers": container.tool_registry.provider_health(),
        "plugins": container.plugin_set.health(),
        "mcp": arcade_mcp_health(container.tool_registry.mcp_health()),
    }
