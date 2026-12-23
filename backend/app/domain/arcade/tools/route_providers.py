"""Route-provider protocol and adapters (AMap, TomTom, Geoapify) for ``route_plan_tool``."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol
from urllib import parse

import httpx

from app.protocol.messages import GeoPoint, Location, RouteSummaryDto
from app.services.geo.amap_pacer import (
    AMapQueueFullError,
    AMapRequestPacer,
    get_shared_amap_pacer,
    is_amap_qps_error,
)
from app.services.geo.global_map_config import (
    GeoapifyConfig,
    MapProviderError,
    TomTomConfig,
    first_geoapify_item,
)


@dataclass(frozen=True)
class AMapConfig:
    """Runtime config for AMap web service calls."""

    api_key: str
    base_url: str
    timeout_seconds: float


class RouteProvider(Protocol):
    """One online routing backend."""

    name: str

    async def plan_route(
        self,
        *,
        mode: str,
        origin: Location,
        destination: Location,
    ) -> RouteSummaryDto: ...


def _route_point_from_location(location: Location, *, source: str) -> GeoPoint:
    return GeoPoint(
        lng=location.lng,
        lat=location.lat,
        coord_system="gcj02",
        source=source,  # type: ignore[arg-type]
        precision="approx",
    )


def _parse_polyline(polyline: str) -> list[GeoPoint]:
    """Parse the AMap ``lng,lat;lng,lat`` polyline into GeoPoints."""
    result: list[GeoPoint] = []
    if not polyline:
        return result
    for point in polyline.split(";"):
        raw = point.strip()
        if not raw:
            continue
        parts = raw.split(",")
        if len(parts) != 2:
            continue
        try:
            lng = float(parts[0])
            lat = float(parts[1])
        except ValueError:
            continue
        result.append(
            GeoPoint(
                lng=lng,
                lat=lat,
                coord_system="gcj02",
                source="route",
                precision="approx",
            )
        )
    return result


class AMapRouteProvider:
    """AMap REST route adapter; the MCP path stays in the tool executor."""

    name = "amap"

    def __init__(
        self,
        config: AMapConfig | None,
        *,
        pacer: AMapRequestPacer | None = None,
    ) -> None:
        self._config = config
        self._pacer = pacer

    async def plan_route(
        self,
        *,
        mode: str,
        origin: Location,
        destination: Location,
    ) -> RouteSummaryDto:
        if not self._config or not self._config.api_key.strip():
            raise RuntimeError("route_unavailable: amap_key_missing")

        endpoint = "/v3/direction/driving" if mode == "driving" else "/v3/direction/walking"
        query = parse.urlencode(
            {
                "key": self._config.api_key,
                "origin": f"{origin.lng},{origin.lat}",
                "destination": f"{destination.lng},{destination.lat}",
            }
        )
        url = self._config.base_url.rstrip("/") + endpoint + "?" + query
        pacer = self._pacer if self._pacer is not None else get_shared_amap_pacer()
        max_attempts = (pacer.max_qps_retries + 1) if pacer is not None else 1
        payload: Any = None
        for attempt in range(max_attempts):
            if pacer is not None:
                try:
                    await pacer.acquire_async()
                except AMapQueueFullError as exc:
                    raise RuntimeError(f"route_unavailable: {exc}") from None
            try:
                async with httpx.AsyncClient(timeout=self._config.timeout_seconds) as client:
                    response = await client.get(url)
                    response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise RuntimeError(f"route_unavailable: amap_http_{exc.response.status_code}") from None
            except (httpx.HTTPError, TimeoutError) as exc:
                # HTTP exception messages may contain the URL and its API key.
                raise RuntimeError(f"route_unavailable: amap_transport_{type(exc).__name__}") from None

            try:
                payload = response.json()
            except json.JSONDecodeError:
                raise RuntimeError("route_unavailable: amap_invalid_json") from None

            if is_amap_qps_error(payload) and pacer is not None and attempt + 1 < max_attempts:
                pacer.penalize()
                continue
            break

        if isinstance(payload, dict) and str(payload.get("status", "1")) != "1":
            code = str(payload.get("infocode", ""))
            safe_code = code if code.isdigit() and len(code) <= 8 else "unknown"
            raise RuntimeError(f"route_unavailable: amap_api_error_{safe_code}")

        route_obj = payload.get("route") if isinstance(payload, dict) else None
        paths = route_obj.get("paths") if isinstance(route_obj, dict) else None
        if not isinstance(paths, list) or not paths:
            raise RuntimeError("route_unavailable: amap_no_route")

        first = paths[0] if isinstance(paths[0], dict) else {}
        try:
            distance_m = int(float(first.get("distance")))
            duration_s = int(float(first.get("duration")))
        except (TypeError, ValueError):
            raise RuntimeError("route_unavailable: amap_invalid_summary") from None

        points: list[GeoPoint] = []
        steps = first.get("steps")
        if isinstance(steps, list):
            for step in steps:
                if not isinstance(step, dict):
                    continue
                step_polyline = step.get("polyline")
                if isinstance(step_polyline, str):
                    points.extend(_parse_polyline(step_polyline))

        return RouteSummaryDto(
            provider="amap",
            mode=mode,
            distance_m=distance_m,
            duration_s=duration_s,
            origin=_route_point_from_location(origin, source="client"),
            destination=_route_point_from_location(destination, source="route"),
            polyline=points,
            hint=None,
        )


class TomTomRouteProvider:
    """TomTom Routing API v1 adapter (coordinates are WGS-84)."""

    name = "tomtom"

    def __init__(self, config: TomTomConfig) -> None:
        self._config = config

    async def plan_route(
        self,
        *,
        mode: str,
        origin: Location,
        destination: Location,
    ) -> RouteSummaryDto:
        if not self._config.configured():
            raise MapProviderError("route_unavailable: tomtom_key_missing")
        travel_mode = "pedestrian" if mode == "walking" else "car"
        route_locations = f"{origin.lat},{origin.lng}:{destination.lat},{destination.lng}"
        url = (
            f"{self._config.base_url.rstrip('/')}/routing/1/calculateRoute/"
            f"{route_locations}/json"
        )
        params = {
            "key": self._config.api_key,
            "travelMode": travel_mode,
            "routeRepresentation": "polyline",
            "traffic": "false",
        }
        try:
            async with httpx.AsyncClient(timeout=self._config.timeout_seconds) as client:
                response = await client.get(url, params=params)
        except (httpx.HTTPError, TimeoutError) as exc:
            raise MapProviderError(
                f"route_unavailable: tomtom_transport_{type(exc).__name__}"
            ) from None
        if response.status_code in (401, 402, 403, 429):
            raise MapProviderError(f"route_unavailable: tomtom_quota_{response.status_code}")
        if response.status_code >= 400:
            raise MapProviderError(f"route_unavailable: tomtom_http_{response.status_code}")
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            raise MapProviderError("route_unavailable: tomtom_invalid_json") from None
        return self._parse_route(payload, mode=mode, origin=origin, destination=destination)

    @staticmethod
    def _parse_route(
        payload: object,
        *,
        mode: str,
        origin: Location,
        destination: Location,
    ) -> RouteSummaryDto:
        routes = payload.get("routes") if isinstance(payload, dict) else None
        if not isinstance(routes, list) or not routes:
            raise MapProviderError("route_unavailable: tomtom_no_route")
        first = routes[0] if isinstance(routes[0], dict) else {}
        summary = first.get("summary") if isinstance(first.get("summary"), dict) else {}
        try:
            distance_m = int(float(summary.get("lengthInMeters")))
            duration_s = int(float(summary.get("travelTimeInSeconds")))
        except (TypeError, ValueError):
            raise MapProviderError("route_unavailable: tomtom_invalid_summary") from None

        points: list[GeoPoint] = []
        legs = first.get("legs")
        if isinstance(legs, list):
            for leg in legs:
                if not isinstance(leg, dict):
                    continue
                leg_points = leg.get("points")
                if not isinstance(leg_points, list):
                    continue
                for point in leg_points:
                    if not isinstance(point, dict):
                        continue
                    try:
                        points.append(
                            GeoPoint(
                                lng=float(point["longitude"]),
                                lat=float(point["latitude"]),
                                coord_system="wgs84",
                                source="route",
                                precision="approx",
                            )
                        )
                    except (KeyError, TypeError, ValueError):
                        continue
        return RouteSummaryDto(
            provider="tomtom",
            mode=mode,
            distance_m=distance_m,
            duration_s=duration_s,
            origin=GeoPoint(
                lng=origin.lng,
                lat=origin.lat,
                coord_system="wgs84",
                source="client",
                precision="approx",
            ),
            destination=GeoPoint(
                lng=destination.lng,
                lat=destination.lat,
                coord_system="wgs84",
                source="route",
                precision="approx",
            ),
            polyline=points,
            hint=None,
        )


class GeoapifyRouteProvider:
    """Geoapify Routing API v1 adapter (coordinates are WGS-84)."""

    name = "geoapify"

    def __init__(self, config: GeoapifyConfig) -> None:
        self._config = config

    async def plan_route(
        self,
        *,
        mode: str,
        origin: Location,
        destination: Location,
    ) -> RouteSummaryDto:
        if not self._config.configured():
            raise MapProviderError("route_unavailable: geoapify_key_missing")
        route_mode = "walk" if mode == "walking" else "drive"
        waypoints = f"{origin.lat},{origin.lng}|{destination.lat},{destination.lng}"
        url = f"{self._config.base_url.rstrip('/')}/v1/routing"
        params = {
            "waypoints": waypoints,
            "mode": route_mode,
            "apiKey": self._config.api_key,
        }
        try:
            async with httpx.AsyncClient(timeout=self._config.timeout_seconds) as client:
                response = await client.get(url, params=params)
        except (httpx.HTTPError, TimeoutError) as exc:
            raise MapProviderError(
                f"route_unavailable: geoapify_transport_{type(exc).__name__}"
            ) from None
        if response.status_code in (401, 402, 403, 429):
            raise MapProviderError(f"route_unavailable: geoapify_quota_{response.status_code}")
        if response.status_code >= 400:
            raise MapProviderError(f"route_unavailable: geoapify_http_{response.status_code}")
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            raise MapProviderError("route_unavailable: geoapify_invalid_json") from None
        return self._parse_route(payload, mode=mode, origin=origin, destination=destination)

    @staticmethod
    def _parse_route(
        payload: object,
        *,
        mode: str,
        origin: Location,
        destination: Location,
    ) -> RouteSummaryDto:
        feature, properties = first_geoapify_item(payload)
        if not properties or not feature:
            raise MapProviderError("route_unavailable: geoapify_no_route")
        try:
            distance_m = int(round(float(properties.get("distance"))))
            duration_s = int(round(float(properties.get("time"))))
        except (TypeError, ValueError):
            raise MapProviderError("route_unavailable: geoapify_invalid_summary") from None

        geometry = feature.get("geometry")
        coordinates: list[Any] = []
        if isinstance(geometry, dict):
            if geometry.get("type") == "LineString" and isinstance(geometry.get("coordinates"), list):
                coordinates = geometry["coordinates"]
            elif geometry.get("type") == "MultiLineString" and isinstance(geometry.get("coordinates"), list):
                for line in geometry["coordinates"]:
                    if isinstance(line, list):
                        coordinates.extend(line)
        points: list[GeoPoint] = []
        for coordinate in coordinates:
            if not isinstance(coordinate, list) or len(coordinate) < 2:
                continue
            try:
                points.append(
                    GeoPoint(
                        lng=float(coordinate[0]),
                        lat=float(coordinate[1]),
                        coord_system="wgs84",
                        source="route",
                        precision="approx",
                    )
                )
            except (TypeError, ValueError):
                continue
        return RouteSummaryDto(
            provider="geoapify",
            mode=mode,
            distance_m=distance_m,
            duration_s=duration_s,
            origin=GeoPoint(
                lng=origin.lng,
                lat=origin.lat,
                coord_system="wgs84",
                source="client",
                precision="approx",
            ),
            destination=GeoPoint(
                lng=destination.lng,
                lat=destination.lat,
                coord_system="wgs84",
                source="route",
                precision="approx",
            ),
            polyline=points,
            hint=None,
        )


__all__ = [
    "AMapConfig",
    "AMapRouteProvider",
    "GeoapifyRouteProvider",
    "RouteProvider",
    "TomTomRouteProvider",
]
