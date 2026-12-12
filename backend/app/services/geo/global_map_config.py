"""Shared config, sanitized errors and helpers for global map providers."""

from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from typing import Any, Literal, TypeVar

GlobalProviderName = Literal["auto", "tomtom", "geoapify"]
PlaceProviderName = Literal["auto", "geoapify", "tomtom"]

_K = TypeVar("_K")
_V = TypeVar("_V")

# Common ISO 3166-1 alpha-3 -> alpha-2 mappings so downstream always receives
# 2-letter country codes even when providers return ISO-3 fields.
_ISO3_TO_ISO2: dict[str, str] = {
    "ARG": "AR", "AUS": "AU", "AUT": "AT", "BEL": "BE", "BRA": "BR",
    "CAN": "CA", "CHE": "CH", "CHL": "CL", "CHN": "CN", "COL": "CO",
    "CZE": "CZ", "DEU": "DE", "DNK": "DK", "ESP": "ES", "FIN": "FI",
    "FRA": "FR", "GBR": "GB", "HKG": "HK", "IDN": "ID", "IND": "IN",
    "IRL": "IE", "ITA": "IT", "JPN": "JP", "KHM": "KH", "KOR": "KR",
    "LAO": "LA", "MAC": "MO", "MEX": "MX", "MMR": "MM", "MNG": "MN",
    "MYS": "MY", "NLD": "NL", "NOR": "NO", "NZL": "NZ", "PER": "PE",
    "PHL": "PH", "POL": "PL", "PRK": "KP", "PRT": "PT", "RUS": "RU",
    "SGP": "SG", "SWE": "SE", "THA": "TH", "TWN": "TW", "USA": "US",
    "VNM": "VN",
}


class MapProviderError(RuntimeError):
    """A provider failure that is safe to surface to callers.

    Messages only contain a stable code (and an HTTP status when relevant);
    request URLs, query strings and credentials are never included.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class TomTomConfig:
    """Runtime config for TomTom web services."""

    api_key: str
    base_url: str = "https://api.tomtom.com"
    timeout_seconds: float = 8.0

    def configured(self) -> bool:
        return bool(self.api_key.strip())


@dataclass(frozen=True)
class GeoapifyConfig:
    """Runtime config for Geoapify web services."""

    api_key: str
    base_url: str = "https://api.geoapify.com"
    timeout_seconds: float = 8.0

    def configured(self) -> bool:
        return bool(self.api_key.strip())


@dataclass(frozen=True)
class GlobalMapConfig:
    """Provider selection plus TomTom/Geoapify credentials."""

    route_provider: GlobalProviderName = "auto"
    reverse_geocoder: GlobalProviderName = "auto"
    place_geocoder: PlaceProviderName = "auto"
    tomtom: TomTomConfig = TomTomConfig(api_key="")
    geoapify: GeoapifyConfig = GeoapifyConfig(api_key="")


class BoundedTtlCache:
    """Thread-safe bounded TTL/LRU cache so long-running servers stay bounded."""

    def __init__(self, *, max_entries: int = 2048) -> None:
        self._entries: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._lock = Lock()
        self._max_entries = max(1, max_entries)

    def get_entry(self, key: _K) -> tuple[bool, _V | None]:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return False, None
            expires_at, value = entry
            if expires_at <= now:
                self._entries.pop(key, None)
                return False, None
            self._entries.move_to_end(key)
            return True, value

    def put_entry(self, key: _K, value: _V, ttl_seconds: float) -> None:
        if ttl_seconds <= 0:
            return
        now = time.monotonic()
        with self._lock:
            self._entries[key] = (now + ttl_seconds, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)


def string_or_none(value: object) -> str | None:
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return None


def normalize_country_code(*candidates: object) -> str | None:
    """Normalize provider country code fields strictly to ISO 3166-1 alpha-2."""
    for candidate in candidates:
        text = string_or_none(candidate)
        if not text:
            continue
        upper = text.upper()
        if len(upper) == 2 and upper.isalpha():
            return upper
        if len(upper) == 3 and upper in _ISO3_TO_ISO2:
            return _ISO3_TO_ISO2[upper]
    return None


def first_geoapify_item(payload: object) -> tuple[dict[str, Any], dict[str, Any]]:
    """Extract ``(feature_or_item, properties)`` from GeoJSON or JSON Geoapify responses."""
    if not isinstance(payload, dict):
        return {}, {}
    features = payload.get("features")
    if isinstance(features, list) and features and isinstance(features[0], dict):
        feature = features[0]
        properties = feature.get("properties")
        return feature, properties if isinstance(properties, dict) else {}
    results = payload.get("results")
    if isinstance(results, list) and results and isinstance(results[0], dict):
        return results[0], results[0]
    return {}, {}


__all__ = [
    "BoundedTtlCache",
    "GeoapifyConfig",
    "GlobalMapConfig",
    "GlobalProviderName",
    "MapProviderError",
    "PlaceProviderName",
    "TomTomConfig",
    "first_geoapify_item",
    "normalize_country_code",
    "string_or_none",
]
