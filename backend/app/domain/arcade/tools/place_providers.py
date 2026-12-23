"""Place/landmark geocoding protocol and provider adapters for ``place_geocode_tool``."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx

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
    normalize_country_code,
    string_or_none,
)

CoordSystem = Literal["wgs84", "gcj02"]


@dataclass(frozen=True)
class GeocodedPlace:
    """A place/landmark resolved to one coordinate pair."""

    lng: float
    lat: float
    coord_system: CoordSystem
    provider: str
    name: str | None = None
    formatted_address: str | None = None
    country_code: str | None = None


class PlaceGeocoder(Protocol):
    """One forward place/landmark geocoding backend."""

    def geocode(
        self,
        *,
        query: str,
        country_code: str | None = None,
        city_name: str | None = None,
    ) -> GeocodedPlace | None: ...


@dataclass(frozen=True)
class AMapPlaceGeocoderConfig:
    """Runtime config for AMap forward geocoding."""

    api_key: str
    base_url: str = "https://restapi.amap.com"
    timeout_seconds: float = 8.0


class AMapPlaceGeocoder:
    """AMap address geocoder; results are GCJ-02."""

    def __init__(
        self,
        config: AMapPlaceGeocoderConfig,
        *,
        pacer: AMapRequestPacer | None = None,
    ) -> None:
        self._config = config
        self._pacer = pacer

    def geocode(
        self,
        *,
        query: str,
        country_code: str | None = None,
        city_name: str | None = None,
    ) -> GeocodedPlace | None:
        text = query.strip()
        if not text:
            return None
        if not self._config.api_key.strip():
            raise MapProviderError("place_geocode_unavailable: amap_key_missing")
        params: dict[str, Any] = {
            "key": self._config.api_key,
            "address": text,
        }
        if city_name:
            params["city"] = city_name.strip()
        url = f"{self._config.base_url.rstrip('/')}/v3/geocode/geo"
        pacer = self._pacer if self._pacer is not None else get_shared_amap_pacer()
        max_attempts = (pacer.max_qps_retries + 1) if pacer is not None else 1
        payload: Any = None
        for attempt in range(max_attempts):
            if pacer is not None:
                try:
                    pacer.acquire_sync()
                except AMapQueueFullError as exc:
                    raise MapProviderError(f"place_geocode_unavailable: {exc}") from None
            try:
                with httpx.Client(timeout=self._config.timeout_seconds) as client:
                    response = client.get(url, params=params)
            except (httpx.HTTPError, TimeoutError) as exc:
                raise MapProviderError(
                    f"place_geocode_unavailable: amap_transport_{type(exc).__name__}"
                ) from None
            if response.status_code >= 400:
                raise MapProviderError(f"place_geocode_unavailable: amap_http_{response.status_code}")
            try:
                payload = response.json()
            except (json.JSONDecodeError, ValueError):
                raise MapProviderError("place_geocode_unavailable: amap_invalid_json") from None
            if is_amap_qps_error(payload) and pacer is not None and attempt + 1 < max_attempts:
                pacer.penalize()
                continue
            break
        if not isinstance(payload, dict) or str(payload.get("status") or "") != "1":
            code = str(payload.get("infocode", "")) if isinstance(payload, dict) else ""
            safe_code = code if code.isdigit() and len(code) <= 8 else "unknown"
            raise MapProviderError(f"place_geocode_unavailable: amap_api_error_{safe_code}")
        geocodes = payload.get("geocodes")
        if not isinstance(geocodes, list) or not geocodes:
            return None
        first = geocodes[0] if isinstance(geocodes[0], dict) else {}
        location = first.get("location")
        if not isinstance(location, str):
            return None
        parts = [part.strip() for part in location.split(",")]
        if len(parts) != 2:
            return None
        try:
            lng, lat = float(parts[0]), float(parts[1])
        except ValueError:
            return None
        formatted = first.get("formatted_address")
        return GeocodedPlace(
            lng=lng,
            lat=lat,
            coord_system="gcj02",
            provider="amap",
            name=formatted if isinstance(formatted, str) else None,
            formatted_address=formatted if isinstance(formatted, str) else None,
            country_code="CN",
        )


class GeoapifyPlaceGeocoder:
    """Geoapify Geocoding Search API v1 adapter (addresses and POIs)."""

    def __init__(self, config: GeoapifyConfig) -> None:
        self._config = config

    def geocode(
        self,
        *,
        query: str,
        country_code: str | None = None,
        city_name: str | None = None,
    ) -> GeocodedPlace | None:
        if not self._config.configured():
            raise MapProviderError("place_geocode_unavailable: geoapify_key_missing")
        text = query.strip()
        if city_name:
            text = f"{text}, {city_name.strip()}"
        url = f"{self._config.base_url.rstrip('/')}/v1/geocode/search"
        params: dict[str, Any] = {
            "text": text,
            "apiKey": self._config.api_key,
            "format": "json",
            "limit": 1,
        }
        normalized_country = (country_code or "").strip().upper()
        if len(normalized_country) == 2:
            params["filter"] = f"countrycode:{normalized_country.lower()}"
        try:
            with httpx.Client(timeout=self._config.timeout_seconds) as client:
                response = client.get(url, params=params)
        except (httpx.HTTPError, TimeoutError) as exc:
            raise MapProviderError(
                f"place_geocode_unavailable: geoapify_transport_{type(exc).__name__}"
            ) from None
        if response.status_code in (401, 402, 403, 429):
            raise MapProviderError(f"place_geocode_unavailable: geoapify_quota_{response.status_code}")
        if response.status_code >= 400:
            raise MapProviderError(f"place_geocode_unavailable: geoapify_http_{response.status_code}")
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            raise MapProviderError("place_geocode_unavailable: geoapify_invalid_json") from None
        return self._parse_place(payload)

    @staticmethod
    def _parse_place(payload: object) -> GeocodedPlace | None:
        item, properties = first_geoapify_item(payload)
        if not item or not properties:
            return None
        lng: float | None = None
        lat: float | None = None
        try:
            lng = float(properties.get("lon"))
            lat = float(properties.get("lat"))
        except (TypeError, ValueError):
            geometry = item.get("geometry")
            coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None
            if isinstance(coordinates, list) and len(coordinates) >= 2:
                try:
                    lng = float(coordinates[0])
                    lat = float(coordinates[1])
                except (TypeError, ValueError):
                    return None
        if lng is None or lat is None:
            return None
        country_code = normalize_country_code(properties.get("country_code"))
        return GeocodedPlace(
            lng=lng,
            lat=lat,
            coord_system="wgs84",
            provider="geoapify",
            name=string_or_none(properties.get("name") or properties.get("address_line1")),
            formatted_address=string_or_none(properties.get("formatted")),
            country_code=country_code,
        )


def _tomtom_position(payload: dict[str, Any]) -> tuple[float, float] | None:
    """Parse coordinates from Orbis v2 GeoJSON points or legacy TomTom shapes."""
    for key in ("position", "geometry"):
        value = payload.get(key)
        if isinstance(value, dict):
            coordinates = value.get("coordinates")
            if isinstance(coordinates, list) and len(coordinates) >= 2:
                try:
                    return float(coordinates[0]), float(coordinates[1])
                except (TypeError, ValueError):
                    pass
    position = payload.get("position")
    if isinstance(position, dict):
        lat = position.get("lat", position.get("latitude"))
        lng = position.get("lon", position.get("lng", position.get("longitude")))
        try:
            return float(lng), float(lat)
        except (TypeError, ValueError):
            return None
    if isinstance(position, str):
        parts = [part.strip() for part in position.split(",")]
        if len(parts) == 2:
            try:
                return float(parts[1]), float(parts[0])
            except ValueError:
                return None
    return None


class TomTomGeocoder:
    """TomTom Orbis Geocoding API v2 adapter (addresses, no POIs)."""

    def __init__(self, config: TomTomConfig) -> None:
        self._config = config

    def geocode(
        self,
        *,
        query: str,
        country_code: str | None = None,
        city_name: str | None = None,
    ) -> GeocodedPlace | None:
        if not self._config.configured():
            raise MapProviderError("place_geocode_unavailable: tomtom_key_missing")
        text = query.strip()
        if city_name:
            text = f"{text}, {city_name.strip()}"
        url = f"{self._config.base_url.rstrip('/')}/maps/orbis/places/geocode"
        params: dict[str, Any] = {"query": text}
        normalized_country = (country_code or "").strip().upper()
        if len(normalized_country) == 2:
            params["countryCodesIso2"] = normalized_country
        headers = {
            "TomTom-Api-Version": "2",
            "TomTom-Api-Key": self._config.api_key,
            "Attributes": "results",
        }
        try:
            with httpx.Client(timeout=self._config.timeout_seconds) as client:
                response = client.get(url, params=params, headers=headers)
        except (httpx.HTTPError, TimeoutError) as exc:
            raise MapProviderError(
                f"place_geocode_unavailable: tomtom_transport_{type(exc).__name__}"
            ) from None
        if response.status_code in (401, 402, 403, 429):
            raise MapProviderError(f"place_geocode_unavailable: tomtom_quota_{response.status_code}")
        if response.status_code >= 400:
            raise MapProviderError(f"place_geocode_unavailable: tomtom_http_{response.status_code}")
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            raise MapProviderError("place_geocode_unavailable: tomtom_invalid_json") from None
        return self._parse_place(payload)

    @staticmethod
    def _parse_place(payload: object) -> GeocodedPlace | None:
        if not isinstance(payload, dict):
            return None
        first: dict[str, Any] | None = None
        properties: dict[str, Any] = {}
        results = payload.get("results")
        features = payload.get("features")
        if isinstance(results, list) and results and isinstance(results[0], dict):
            first = results[0]
            properties = first
        elif isinstance(features, list) and features and isinstance(features[0], dict):
            first = features[0]
            raw_props = first.get("properties")
            properties = raw_props if isinstance(raw_props, dict) else first
        if first is None:
            return None
        position = _tomtom_position(first) or _tomtom_position(properties)
        if position is None:
            return None
        raw_address = properties.get("address")
        address = raw_address if isinstance(raw_address, dict) else {}
        country_code = normalize_country_code(
            address.get("countryCodeIso2"),
            address.get("countryCode"),
            properties.get("countryCodeIso2"),
            properties.get("countryCode"),
            address.get("countryCodeISO3"),
        )
        name = string_or_none(
            properties.get("title")
            or address.get("freeformAddress")
            or address.get("streetName")
            or properties.get("name")
        )
        return GeocodedPlace(
            lng=position[0],
            lat=position[1],
            coord_system="wgs84",
            provider="tomtom",
            name=name,
            formatted_address=string_or_none(
                address.get("freeformAddress") or address.get("formattedAddress")
            ),
            country_code=country_code,
        )


__all__ = [
    "AMapPlaceGeocoder",
    "AMapPlaceGeocoderConfig",
    "CoordSystem",
    "GeocodedPlace",
    "GeoapifyPlaceGeocoder",
    "PlaceGeocoder",
    "TomTomGeocoder",
]
