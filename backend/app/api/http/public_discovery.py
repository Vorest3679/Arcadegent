"""HTTP API layer: public discovery endpoints (public OpenAPI, llms.txt, agents.txt, robots.txt)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.routing import APIRoute

from app.core.config import Settings

router = APIRouter(tags=["public-discovery"])

PUBLIC_OPENAPI_PATH = "/api/v1/openapi.json"
PUBLIC_OPENAPI_ALLOWED_PATHS: frozenset[str] = frozenset(
    {
        "/health",
        "/api/arcades",
        "/api/arcades/{shop_id}",
        "/api/regions/countries",
        "/api/regions/provinces",
        "/api/regions/cities",
        "/api/regions/counties",
        "/api/v1/chat",
        "/api/v1/chat/sessions/{session_id}",
        "/api/v1/chat/sessions/{session_id}/runs/{run_id}/events",
        "/api/v1/chat/sessions/{session_id}/runs/{run_id}/cancel",
    }
)

_PUBLIC_DISCOVERY_CACHE_HEADERS = {"Cache-Control": "public, max-age=300"}
_ROBOTS_CACHE_HEADERS = {"Cache-Control": "public, max-age=3600"}

# Keep byte-for-byte parity with apps/web/public/robots.txt (guarded by integration tests).
ROBOTS_TXT = """# Arcadegent robots.txt
# Public discovery endpoints: /api/v1/openapi.json, /llms.txt, /agents.txt
# Search-focused AI crawlers (e.g. OAI-SearchBot, PerplexityBot, Claude-SearchBot, DuckAssistBot)
# inherit the default policy below.

User-agent: *
Allow: /
Allow: /arcades
Allow: /arcade/
Allow: /llms.txt
Allow: /agents.txt
Allow: /api/v1/openapi.json
Disallow: /internal/
Disallow: /chat
Disallow: /map-tiles/
Disallow: /api/

# Disallow bulk model-training crawlers.
User-agent: GPTBot
User-agent: ClaudeBot
User-agent: CCBot
User-agent: Google-Extended
User-agent: Bytespider
User-agent: Applebot-Extended
User-agent: Meta-ExternalAgent
User-agent: Amazonbot
User-agent: Diffbot
User-agent: Omgilibot
Disallow: /
"""


def _public_url(public_site_url: str, path: str) -> str:
    if not public_site_url:
        return path
    return f"{public_site_url}{path}"


def build_public_openapi_schema(app: FastAPI, settings: Settings) -> dict[str, Any]:
    """Build a curated OpenAPI schema exposing only documented public endpoints."""
    public_routes = [
        route
        for route in app.routes
        if isinstance(route, APIRoute) and route.path in PUBLIC_OPENAPI_ALLOWED_PATHS
    ]
    chat_status = (
        "Enabled on this deployment."
        if settings.public_api_enabled
        else "Currently disabled on this deployment (PUBLIC_API_ENABLED=false; returns 503 public_api_disabled)."
    )
    schema = get_openapi(
        title=f"{settings.app_name} (Public API)",
        version=settings.app_version,
        description=(
            "Public HTTP/SSE API for Arcadegent rhythm-game arcade lookup and optional "
            "BYOK Public Chat API v1. Browser-only session, geocoding, speech, and internal "
            "endpoints are intentionally excluded.\n\n"
            f"Public Chat API v1 status: {chat_status}"
        ),
        routes=public_routes,
        tags=[
            {"name": "health", "description": "Minimal public liveness probe."},
            {"name": "arcades", "description": "Public read-only rhythm-game arcade search and venue detail."},
            {"name": "regions", "description": "Public read-only administrative region lookup."},
            {
                "name": "public-chat",
                "description": (
                    "BYOK Public Chat API v1 (Authorization: Bearer <deepseek-api-key>, "
                    f"fixed model deepseek-flash). {chat_status}"
                ),
            },
        ],
    )
    schema.setdefault("info", {})["x-public-chat-enabled"] = settings.public_api_enabled
    if settings.public_site_url:
        schema["servers"] = [{"url": settings.public_site_url}]

    return schema


def render_llms_txt(settings: Settings) -> str:
    """Render llms.txt Markdown index reflecting current deployment public capabilities."""
    base = settings.public_site_url
    chat_status = (
        "enabled on this deployment"
        if settings.public_api_enabled
        else "disabled on this deployment (`PUBLIC_API_ENABLED=false`; endpoints return `503 public_api_disabled`)"
    )
    lines = [
        "# Arcadegent",
        "",
        "> Global rhythm-game arcade locator, structured venue API, and AI route assistant covering 7,500+ venues.",
        "",
        "## Overview",
        "",
        f"- Public read-only arcade and region endpoints require no authentication (rate limit: {settings.arcade_list_requests_per_minute} req/min per IP).",
        "- Coordinates default to `wgs84`; Mainland China distance queries also accept `origin_coord_system=gcj02`.",
        f"- Public Chat API v1 (`/api/v1/chat`) is currently {chat_status}. It uses BYOK authentication via `Authorization: Bearer <deepseek-api-key>` (fixed upstream `deepseek-flash`; no cookies or query tokens; rate limit: {settings.public_api_requests_per_minute} req/min).",
        "- Dataset attribution and license: venue data is sourced from nearcade (https://nearcade.cn/, with overseas venues via Zenius -I- vanisher.com) and originally map.bemanicn.com, published under MPL-2.0. Application code is MIT licensed.",
        "",
        "## Discovery",
        "",
        f"- [Public OpenAPI Schema]({_public_url(base, PUBLIC_OPENAPI_PATH)}): Machine-readable OpenAPI 3.1 contract for all public endpoints.",
        f"- [Agent Access Policy]({_public_url(base, '/agents.txt')}): Automated agent access rules, authentication model, and rate limits.",
        f"- [Robots Policy]({_public_url(base, '/robots.txt')}): Crawler allow/disallow directives.",
        "",
        "## Public Read-Only API",
        "",
        f"- [Health Check]({_public_url(base, '/health')}): `GET /health` — minimal public liveness probe.",
        f"- [Search Arcades]({_public_url(base, '/api/arcades')}): `GET /api/arcades` — filter by `keyword`, `shop_name`, `title_name`, `country_code`, `province_code`, `city_code`, `county_code`, `has_arcades`, distance (`origin_lng`, `origin_lat`, `origin_coord_system`), `sort_by`, `sort_order`, `page`, and `page_size`.",
        f"- [Arcade Detail]({_public_url(base, '/api/arcades/{shop_id}')}): `GET /api/arcades/{{shop_id}}` — venue metadata, rhythm-game titles, pricing, hours, and coordinates.",
        f"- [Countries]({_public_url(base, '/api/regions/countries')}): `GET /api/regions/countries` — countries and venue counts.",
        f"- [Provinces]({_public_url(base, '/api/regions/provinces')}): `GET /api/regions/provinces` — provinces/states (optional `country_code`).",
        f"- [Cities]({_public_url(base, '/api/regions/cities')}): `GET /api/regions/cities` — cities by `province_code` or `country_code`.",
        f"- [Counties]({_public_url(base, '/api/regions/counties')}): `GET /api/regions/counties` — counties/districts by `city_code`.",
        "",
        "## Public Chat API v1 (BYOK)",
        "",
        f"Status: {chat_status}.",
        "",
        f"- [Submit Chat Turn]({_public_url(base, '/api/v1/chat')}): `POST /api/v1/chat` — synchronous JSON (`stream=false`, HTTP 200/202) or SSE (`stream=true`).",
        f"- [Get Session Snapshot]({_public_url(base, '/api/v1/chat/sessions/{session_id}')}): `GET /api/v1/chat/sessions/{{session_id}}` — sanitized session history and run state.",
        f"- [Stream Run Events]({_public_url(base, '/api/v1/chat/sessions/{session_id}/runs/{run_id}/events')}): `GET /api/v1/chat/sessions/{{session_id}}/runs/{{run_id}}/events` — resume SSE stream via `last_event_id` or `Last-Event-ID`.",
        f"- [Cancel Run]({_public_url(base, '/api/v1/chat/sessions/{session_id}/runs/{run_id}/cancel')}): `POST /api/v1/chat/sessions/{{session_id}}/runs/{{run_id}}/cancel` — idempotently cancel an active run.",
        "",
        "## Web Pages",
        "",
        f"- [Home]({_public_url(base, '/')}): Arcadegent web interface.",
        f"- [Arcade Directory]({_public_url(base, '/arcades')}): Interactive global arcade directory and filters.",
        "",
        "## Restricted Endpoints",
        "",
        "- Browser-only and internal endpoints (`/api/chat*`, `/api/stream/*`, `/api/location/reverse-geocode`, `/api/speech/*`, `/map-tiles/*`, `/internal/*`) are not part of the public API contract and must not be called by external agents.",
        "",
    ]
    return "\n".join(lines)


def render_agents_txt(settings: Settings) -> str:
    """Render agents.txt access policy and capability entrypoint for automated agents."""
    base = settings.public_site_url
    chat_enabled = settings.public_api_enabled
    chat_rule = "Allow: /api/v1/chat" if chat_enabled else "Disallow: /api/v1/chat"
    lines = [
        "# Arcadegent agents.txt",
        "# Access policy and discovery metadata for automated AI agents.",
        "# Note: This service exposes REST/SSE public APIs (not an A2A JSON-RPC endpoint).",
        "",
        f"OpenAPI: {_public_url(base, PUBLIC_OPENAPI_PATH)}",
        f"LLMs: {_public_url(base, '/llms.txt')}",
        f"Robots: {_public_url(base, '/robots.txt')}",
        f"Public-Chat-API: {'enabled' if chat_enabled else 'disabled'}",
        "Auth-Read-API: none",
        "Auth-Public-Chat-API: bearer-byok (Authorization: Bearer <deepseek-api-key>; no cookies or query params)",
        f"Rate-Limit-Arcades: {settings.arcade_list_requests_per_minute}/minute per IP",
        f"Rate-Limit-Public-Chat: {settings.public_api_requests_per_minute}/minute per IP and per key",
        (
            "Max-Concurrent-Streams-Public-Chat: "
            f"{settings.public_api_max_streams_per_principal} per key, "
            f"{settings.public_api_max_streams_per_ip} per IP"
        ),
        "Dataset-License: MPL-2.0 (attribution: https://nearcade.cn/)",
        "Code-License: MIT",
        "",
        "User-agent: *",
        "Allow: /health",
        "Allow: /api/v1/openapi.json",
        "Allow: /api/arcades",
        "Allow: /api/regions/",
        "Allow: /llms.txt",
        "Allow: /agents.txt",
        "Allow: /robots.txt",
        chat_rule,
        "Disallow: /internal/",
        "Disallow: /chat",
        "Disallow: /map-tiles/",
        "Disallow: /api/chat",
        "Disallow: /api/stream/",
        "Disallow: /api/location/",
        "Disallow: /api/speech/",
        "",
    ]
    return "\n".join(lines)


@router.get(PUBLIC_OPENAPI_PATH, include_in_schema=False)
async def get_public_openapi(request: Request) -> JSONResponse:
    cached = getattr(request.app.state, "public_openapi_schema", None)
    if cached is None:
        cached = build_public_openapi_schema(request.app, request.app.state.settings)
        request.app.state.public_openapi_schema = cached
    return JSONResponse(
        content=cached,
        media_type="application/json",
        headers=_PUBLIC_DISCOVERY_CACHE_HEADERS,
    )


@router.get("/llms.txt", include_in_schema=False)
async def get_llms_txt(request: Request) -> PlainTextResponse:
    content = render_llms_txt(request.app.state.settings)
    return PlainTextResponse(
        content=content,
        media_type="text/markdown; charset=utf-8",
        headers=_PUBLIC_DISCOVERY_CACHE_HEADERS,
    )


@router.get("/agents.txt", include_in_schema=False)
async def get_agents_txt(request: Request) -> PlainTextResponse:
    content = render_agents_txt(request.app.state.settings)
    return PlainTextResponse(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers=_PUBLIC_DISCOVERY_CACHE_HEADERS,
    )


@router.get("/robots.txt", include_in_schema=False)
async def get_robots_txt() -> PlainTextResponse:
    return PlainTextResponse(
        content=ROBOTS_TXT,
        media_type="text/plain; charset=utf-8",
        headers=_ROBOTS_CACHE_HEADERS,
    )
