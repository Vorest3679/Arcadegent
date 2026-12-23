"""Arcade host services: map clients and payload mapping built once from settings.

``container.py`` only connects layers; the arcade-specific host objects are
built here.  Global map config is resolved once (explicit plugin overrides on
top of ``Settings``) and shared by both host reverse geocoding and the arcade
plugin's route / place-geocode tools so both layers never diverge.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.services.geo.amap_pacer import AMapRequestPacer, configure_shared_amap_pacer
from app.services.geo.amap_reverse_geocoder import AMapReverseGeocoder, AMapReverseGeocoderConfig
from app.services.arcade.arcade_geo_resolver import ArcadeGeoResolver, ArcadeGeoResolverConfig
from app.services.arcade.arcade_payload_mapper import ArcadePayloadMapper
from app.services.geo.global_map_config import GeoapifyConfig, GlobalMapConfig, TomTomConfig
from app.services.geo.global_reverse_geocoder import CompositeReverseGeocoder


@dataclass(frozen=True)
class ArcadeServices:
    reverse_geocoder: CompositeReverseGeocoder
    geo_resolver: ArcadeGeoResolver
    payload_mapper: ArcadePayloadMapper
    global_map: GlobalMapConfig
    amap_pacer: AMapRequestPacer


def _global_map_from_settings(settings: Settings) -> GlobalMapConfig:
    return GlobalMapConfig(
        route_provider=settings.global_route_provider,
        reverse_geocoder=settings.global_reverse_geocoder,
        place_geocoder=settings.global_place_geocoder,
        tomtom=TomTomConfig(
            api_key=settings.tomtom_api_key,
            base_url=settings.tomtom_base_url,
            timeout_seconds=settings.global_map_timeout_seconds,
        ),
        geoapify=GeoapifyConfig(
            api_key=settings.geoapify_api_key,
            base_url=settings.geoapify_base_url,
            timeout_seconds=settings.global_map_timeout_seconds,
        ),
    )


def resolve_global_map_config(
    settings: Settings,
    *,
    plugin_overrides: Mapping[str, Any] | None = None,
    global_map_config: GlobalMapConfig | None = None,
) -> GlobalMapConfig:
    """Resolve one unified ``GlobalMapConfig`` from ``Settings`` + explicit plugin overrides."""
    if global_map_config is not None:
        return global_map_config
    base = _global_map_from_settings(settings)
    if not plugin_overrides:
        return base
    timeout = float(plugin_overrides.get("timeout_seconds", settings.global_map_timeout_seconds))
    return GlobalMapConfig(
        route_provider=plugin_overrides.get("route_provider", base.route_provider),
        reverse_geocoder=plugin_overrides.get("reverse_geocoder", base.reverse_geocoder),
        place_geocoder=plugin_overrides.get("place_geocoder", base.place_geocoder),
        tomtom=TomTomConfig(
            api_key=plugin_overrides.get("tomtom_api_key", base.tomtom.api_key),
            base_url=plugin_overrides.get("tomtom_base_url", base.tomtom.base_url),
            timeout_seconds=timeout,
        ),
        geoapify=GeoapifyConfig(
            api_key=plugin_overrides.get("geoapify_api_key", base.geoapify.api_key),
            base_url=plugin_overrides.get("geoapify_base_url", base.geoapify.base_url),
            timeout_seconds=timeout,
        ),
    )


def build_arcade_services(
    settings: Settings,
    *,
    payload_mapper: ArcadePayloadMapper | None = None,
    global_map_overrides: Mapping[str, Any] | None = None,
    global_map_config: GlobalMapConfig | None = None,
) -> ArcadeServices:
    """Build map clients and the payload mapper; ``payload_mapper`` replaces the default one."""
    amap_pacer = configure_shared_amap_pacer(
        max_qps=settings.amap_max_qps,
        max_queue_size=settings.amap_max_queue_size,
        max_wait_seconds=settings.amap_max_wait_seconds,
    )
    amap_reverse_geocoder = AMapReverseGeocoder(
        config=AMapReverseGeocoderConfig(
            api_key=settings.amap_api_key,
            base_url=settings.amap_base_url,
            timeout_seconds=settings.amap_timeout_seconds,
        ),
        pacer=amap_pacer,
    )
    global_map = resolve_global_map_config(
        settings,
        plugin_overrides=global_map_overrides,
        global_map_config=global_map_config,
    )
    reverse_geocoder = CompositeReverseGeocoder(
        amap=amap_reverse_geocoder,
        global_map=global_map,
        cache_seconds=settings.reverse_geocode_cache_seconds,
        grid_degrees=settings.reverse_geocode_grid_degrees,
    )
    geo_resolver = ArcadeGeoResolver(
        config=ArcadeGeoResolverConfig(
            api_key=settings.amap_api_key,
            base_url=settings.amap_base_url,
            cache_path=settings.arcade_geo_cache_path,
            request_timeout_seconds=settings.arcade_geo_request_timeout_seconds,
            sync_limit=settings.arcade_geo_sync_limit,
            max_workers=settings.arcade_geo_max_workers,
        ),
        pacer=amap_pacer,
    )
    mapper = payload_mapper or ArcadePayloadMapper(geo_resolver=geo_resolver)
    return ArcadeServices(
        reverse_geocoder=reverse_geocoder,
        geo_resolver=geo_resolver,
        payload_mapper=mapper,
        global_map=global_map,
        amap_pacer=amap_pacer,
    )


def arcade_mcp_health(health: dict[str, Any]) -> dict[str, Any]:
    """Expose the arcade field name on top of the generic MCP health payload.

    The gateway reports ``selected_tools`` keyed by selector name. The arcade
    host presents the route selector as ``selected_route_tool``; other host
    field names, if any, stay unchanged.
    """
    servers = health.get("servers")
    if not isinstance(servers, dict):
        return health
    mapped = dict(health)
    mapped_servers: dict[str, Any] = {}
    for name, state in servers.items():
        if isinstance(state, dict):
            state = dict(state)
            selected = state.pop("selected_tools", None)
            state["selected_route_tool"] = (
                selected.get("route") if isinstance(selected, dict) else None
            )
        mapped_servers[name] = state
    mapped["servers"] = mapped_servers
    return mapped


__all__ = [
    "ArcadeServices",
    "arcade_mcp_health",
    "build_arcade_services",
    "resolve_global_map_config",
]
