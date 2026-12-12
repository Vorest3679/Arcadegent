"""Service layer: composite global reverse geocoding (AMap + TomTom + Geoapify).

Mainland coordinates use AMap exclusively and are never forwarded to overseas
providers.  Hong Kong, Macao, Taiwan and overseas coordinates use TomTom
(primary) and Geoapify (fallback).
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.protocol.messages import ReverseGeocodeRequest, ReverseGeocodeResponse
from app.services.geo.amap_reverse_geocoder import AMapReverseGeocoder
from app.services.geo.geo_region import is_in_mainland_china
from app.services.geo.global_map_config import (
    BoundedTtlCache,
    GeoapifyConfig,
    GlobalMapConfig,
    MapProviderError,
    TomTomConfig,
    first_geoapify_item,
    normalize_country_code,
    string_or_none,
)


def _region_text(*parts: str | None) -> str | None:
    ordered: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not part or part in seen:
            continue
        seen.add(part)
        ordered.append(part)
    return " / ".join(ordered) if ordered else None


def _unresolved(lookup: ReverseGeocodeRequest) -> ReverseGeocodeResponse:
    return ReverseGeocodeResponse(
        lng=lookup.lng,
        lat=lookup.lat,
        accuracy_m=lookup.accuracy_m,
        resolved=False,
    )


class TomTomReverseGeocoder:
    """TomTom Orbis Reverse Geocoding API v2 adapter."""

    def __init__(self, config: TomTomConfig) -> None:
        self._config = config

    def reverse_geocode(self, lookup: ReverseGeocodeRequest) -> ReverseGeocodeResponse:
        if not self._config.configured():
            raise MapProviderError("reverse_geocode_unavailable: tomtom_key_missing")
        url = f"{self._config.base_url.rstrip('/')}/maps/orbis/places/reverseGeocode"
        params = {
            "position": f"{lookup.lng},{lookup.lat}",
            "radiusInMeters": 100,
        }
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
                f"reverse_geocode_unavailable: tomtom_transport_{type(exc).__name__}"
            ) from None
        if response.status_code in (401, 402, 403, 429):
            raise MapProviderError(
                f"reverse_geocode_unavailable: tomtom_quota_{response.status_code}"
            )
        if response.status_code >= 400:
            raise MapProviderError(
                f"reverse_geocode_unavailable: tomtom_http_{response.status_code}"
            )
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            raise MapProviderError("reverse_geocode_unavailable: tomtom_invalid_json") from None
        return self._parse_reverse(payload, lookup)

    @classmethod
    def _parse_reverse(
        cls,
        payload: object,
        lookup: ReverseGeocodeRequest,
    ) -> ReverseGeocodeResponse:
        base = {
            "lng": lookup.lng,
            "lat": lookup.lat,
            "accuracy_m": lookup.accuracy_m,
        }
        first = cls._first_address(payload)
        if first is None:
            return ReverseGeocodeResponse(**base, resolved=False)
        raw_address = first.get("address")
        address = raw_address if isinstance(raw_address, dict) else {}
        country_code = normalize_country_code(
            address.get("countryCodeIso2"),
            address.get("countryCode"),
            first.get("countryCodeIso2"),
            first.get("countryCode"),
            address.get("countryCodeISO3"),
        )
        province = string_or_none(
            address.get("countrySubdivision")
            or address.get("countrySubdivisionName")
            or address.get("state")
        )
        city = string_or_none(
            address.get("municipality")
            or address.get("city")
            or address.get("municipalitySubdivision")
        )
        district = string_or_none(
            address.get("district")
            or address.get("municipalitySecondarySubdivision")
        )
        formatted_address = string_or_none(
            address.get("freeformAddress")
            or address.get("formattedAddress")
            or first.get("formattedAddress")
        )
        region_text = formatted_address or _region_text(province, city, district)
        resolved = bool(formatted_address or region_text or country_code)
        return ReverseGeocodeResponse(
            **base,
            country_code=country_code,
            province=province,
            city=city,
            district=district,
            formatted_address=formatted_address,
            region_text=region_text,
            resolved=resolved,
        )

    @staticmethod
    def _first_address(payload: object) -> dict[str, Any] | None:
        if not isinstance(payload, dict):
            return None
        if payload.get("type") == "Feature" and isinstance(payload.get("properties"), dict):
            return payload["properties"]
        for key in ("addresses", "results", "features"):
            values = payload.get(key)
            if isinstance(values, list) and values and isinstance(values[0], dict):
                first = values[0]
                if key == "features":
                    properties = first.get("properties")
                    if isinstance(properties, dict):
                        return properties
                return first
        return None


class GeoapifyReverseGeocoder:
    """Geoapify Reverse Geocoding API v1 adapter."""

    def __init__(self, config: GeoapifyConfig) -> None:
        self._config = config

    def reverse_geocode(self, lookup: ReverseGeocodeRequest) -> ReverseGeocodeResponse:
        if not self._config.configured():
            raise MapProviderError("reverse_geocode_unavailable: geoapify_key_missing")
        url = f"{self._config.base_url.rstrip('/')}/v1/geocode/reverse"
        params = {
            "lat": lookup.lat,
            "lon": lookup.lng,
            "apiKey": self._config.api_key,
            "format": "json",
        }
        try:
            with httpx.Client(timeout=self._config.timeout_seconds) as client:
                response = client.get(url, params=params)
        except (httpx.HTTPError, TimeoutError) as exc:
            raise MapProviderError(
                f"reverse_geocode_unavailable: geoapify_transport_{type(exc).__name__}"
            ) from None
        if response.status_code in (401, 402, 403, 429):
            raise MapProviderError(
                f"reverse_geocode_unavailable: geoapify_quota_{response.status_code}"
            )
        if response.status_code >= 400:
            raise MapProviderError(
                f"reverse_geocode_unavailable: geoapify_http_{response.status_code}"
            )
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            raise MapProviderError("reverse_geocode_unavailable: geoapify_invalid_json") from None
        return self._parse_reverse(payload, lookup)

    @staticmethod
    def _parse_reverse(payload: object, lookup: ReverseGeocodeRequest) -> ReverseGeocodeResponse:
        base = {
            "lng": lookup.lng,
            "lat": lookup.lat,
            "accuracy_m": lookup.accuracy_m,
        }
        _, properties = first_geoapify_item(payload)
        if not properties:
            return ReverseGeocodeResponse(**base, resolved=False)
        country_code = normalize_country_code(properties.get("country_code"))
        province = string_or_none(properties.get("state"))
        city = string_or_none(properties.get("city") or properties.get("county"))
        district = string_or_none(properties.get("district") or properties.get("suburb"))
        formatted_address = string_or_none(properties.get("formatted") or properties.get("address_line1"))
        region_text = formatted_address or _region_text(province, city, district)
        return ReverseGeocodeResponse(
            **base,
            country_code=country_code,
            province=province,
            city=city,
            district=district,
            formatted_address=formatted_address,
            region_text=region_text,
            resolved=bool(formatted_address or region_text or country_code),
        )


class CompositeReverseGeocoder:
    """Route browser coordinates to AMap (mainland) or global providers (overseas)."""

    def __init__(
        self,
        *,
        amap: AMapReverseGeocoder | None = None,
        global_map: GlobalMapConfig | None = None,
        cache_seconds: float = 600.0,
        grid_degrees: float = 0.001,
        max_cache_entries: int = 2048,
    ) -> None:
        self._amap = amap
        self._global_map = global_map or GlobalMapConfig()
        self._tomtom = (
            TomTomReverseGeocoder(self._global_map.tomtom)
            if self._global_map.tomtom.configured()
            else None
        )
        self._geoapify = (
            GeoapifyReverseGeocoder(self._global_map.geoapify)
            if self._global_map.geoapify.configured()
            else None
        )
        self._cache = BoundedTtlCache(max_entries=max_cache_entries)
        self._cache_seconds = max(0.0, cache_seconds)
        self._grid = max(0.00001, grid_degrees)

    def _global_candidates(self) -> list[Any]:
        if self._global_map.reverse_geocoder == "geoapify":
            order = [self._geoapify, self._tomtom]
        else:
            order = [self._tomtom, self._geoapify]
        return [provider for provider in order if provider is not None]

    def reverse_geocode(self, lookup: ReverseGeocodeRequest) -> ReverseGeocodeResponse:
        key = (round(lookup.lng / self._grid), round(lookup.lat / self._grid))
        if self._cache_seconds > 0:
            hit, cached = self._cache.get_entry(key)
            if hit and cached is not None:
                return cached.model_copy(
                    update={
                        "lng": lookup.lng,
                        "lat": lookup.lat,
                        "accuracy_m": lookup.accuracy_m,
                    }
                )

        response: ReverseGeocodeResponse | None = None
        if is_in_mainland_china(lookup.lng, lookup.lat):
            # Never forward precise mainland user coordinates to overseas providers.
            response = self._try_amap(lookup)
        else:
            response = self._try_global(lookup)
        result = response or _unresolved(lookup)
        if self._cache_seconds > 0:
            ttl = self._cache_seconds if result.resolved else min(self._cache_seconds, 60.0)
            self._cache.put_entry(key, result, ttl)
        return result

    def _try_amap(self, lookup: ReverseGeocodeRequest) -> ReverseGeocodeResponse | None:
        if self._amap is None:
            return None
        try:
            result = self._amap.reverse_geocode(lookup)
        except Exception:
            return None
        if result.resolved and not result.country_code:
            result = result.model_copy(update={"country_code": "CN"})
        return result

    def _try_global(self, lookup: ReverseGeocodeRequest) -> ReverseGeocodeResponse | None:
        last_unresolved: ReverseGeocodeResponse | None = None
        for provider in self._global_candidates():
            try:
                result = provider.reverse_geocode(lookup)
            except MapProviderError:
                continue
            except Exception:
                continue
            if result.resolved:
                return result
            last_unresolved = result
        return last_unresolved


__all__ = [
    "CompositeReverseGeocoder",
    "GeoapifyReverseGeocoder",
    "TomTomReverseGeocoder",
]
