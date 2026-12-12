"""Tool layer: resolve landmarks/stations across mainland AMap and global providers."""

from __future__ import annotations

import hashlib

from app.domain.arcade.tools.place_providers import (
    AMapPlaceGeocoder,
    AMapPlaceGeocoderConfig,
    GeocodedPlace,
    GeoapifyPlaceGeocoder,
    PlaceGeocoder,
    TomTomGeocoder,
)
from app.domain.arcade.tools.route_providers import AMapConfig
from app.services.geo.global_map_config import BoundedTtlCache, GlobalMapConfig, MapProviderError


class PlaceGeocodeTool:
    """Place/landmark geocoding facade with provider selection and bounded caching."""

    def __init__(
        self,
        amap_config: AMapConfig | None = None,
        global_map_config: GlobalMapConfig | None = None,
        *,
        amap: PlaceGeocoder | None = None,
        cache_seconds: float = 86400.0,
        max_cache_entries: int = 2048,
    ) -> None:
        if amap is not None:
            self._amap: PlaceGeocoder | None = amap
        elif amap_config is not None:
            self._amap = AMapPlaceGeocoder(
                AMapPlaceGeocoderConfig(
                    api_key=amap_config.api_key,
                    base_url=amap_config.base_url,
                    timeout_seconds=amap_config.timeout_seconds,
                )
            )
        else:
            self._amap = None

        self._global_map = global_map_config or GlobalMapConfig()
        self._geoapify: PlaceGeocoder | None = (
            GeoapifyPlaceGeocoder(self._global_map.geoapify)
            if self._global_map.geoapify.configured()
            else None
        )
        self._tomtom: PlaceGeocoder | None = (
            TomTomGeocoder(self._global_map.tomtom)
            if self._global_map.tomtom.configured()
            else None
        )
        self._cache = BoundedTtlCache(max_entries=max_cache_entries)
        self._cache_seconds = max(0.0, cache_seconds)

    def _cache_key(self, query: str, country_code: str | None, city_name: str | None) -> str:
        payload = "|".join(
            [
                query.strip().casefold(),
                (country_code or "").strip().upper(),
                (city_name or "").strip().casefold(),
            ]
        )
        return hashlib.sha1(payload.encode("utf-8")).hexdigest()

    def _global_candidates(self) -> list[PlaceGeocoder]:
        if self._global_map.place_geocoder == "tomtom":
            order: list[PlaceGeocoder | None] = [self._tomtom, self._geoapify]
        else:
            order = [self._geoapify, self._tomtom]
        return [provider for provider in order if provider is not None]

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
        key = self._cache_key(text, country_code, city_name)
        if self._cache_seconds > 0:
            cached, place = self._cache.get_entry(key)
            if cached:
                return place

        normalized_country = (country_code or "").strip().upper()
        result: GeocodedPlace | None = None
        if normalized_country == "CN":
            result = self._try_amap(text, city_name)
            if result is None:
                result = self._try_global(text, normalized_country, city_name)
        elif normalized_country:
            # Explicit non-CN country (JP, US, TW, HK, MO, ...): never fall back
            # to AMap, which would fuzzy-match a mainland Chinese address.
            result = self._try_global(text, normalized_country, city_name)
        else:
            result = self._try_global(text, "", city_name)
            if result is None:
                result = self._try_amap(text, city_name)
        if self._cache_seconds > 0:
            ttl = self._cache_seconds if result is not None else min(self._cache_seconds, 300.0)
            self._cache.put_entry(key, result, ttl)
        return result

    def _try_amap(self, query: str, city_name: str | None) -> GeocodedPlace | None:
        if self._amap is None:
            return None
        try:
            return self._amap.geocode(query=query, country_code="CN", city_name=city_name)
        except MapProviderError:
            return None
        except Exception:
            return None

    def _try_global(
        self,
        query: str,
        country_code: str,
        city_name: str | None,
    ) -> GeocodedPlace | None:
        for provider in self._global_candidates():
            try:
                place = provider.geocode(
                    query=query,
                    country_code=country_code or None,
                    city_name=city_name,
                )
            except MapProviderError:
                continue
            except Exception:
                continue
            if place is not None:
                return place
        return None


__all__ = ["PlaceGeocodeTool"]
