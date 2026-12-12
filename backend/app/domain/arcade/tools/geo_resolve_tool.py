"""Tool layer: provider resolver for map-related requests without direct API calls."""

from __future__ import annotations

from app.protocol.messages import ProviderType
from app.services.geo.geo_region import is_in_mainland_china
from app.services.geo.global_map_config import GlobalMapConfig

_HK_MO_TW_PREFIXES = {"71", "81", "82"}


def active_global_route_provider(config: GlobalMapConfig) -> ProviderType:
    """Select the active overseas route provider from ``GlobalMapConfig``."""
    if config.route_provider == "tomtom" and config.tomtom.configured():
        return "tomtom"
    if config.route_provider == "geoapify" and config.geoapify.configured():
        return "geoapify"
    if config.tomtom.configured():
        return "tomtom"
    if config.geoapify.configured():
        return "geoapify"
    return "none"


class GeoResolveTool:
    """Resolve the map provider from an admin code or a coordinate pair."""

    def __init__(self, global_provider: ProviderType = "tomtom") -> None:
        self._global_provider = global_provider if global_provider in {"tomtom", "geoapify"} else "none"

    @classmethod
    def from_global_map_config(cls, config: GlobalMapConfig | None = None) -> GeoResolveTool:
        return cls(global_provider=active_global_route_provider(config or GlobalMapConfig()))

    def resolve_provider(
        self,
        province_code: str | None = None,
        *,
        country_code: str | None = None,
        lng: float | None = None,
        lat: float | None = None,
    ) -> ProviderType:
        normalized_country = (country_code or "").strip().upper()
        if normalized_country:
            if normalized_country != "CN":
                return self._global_provider
            if not province_code:
                return "amap"
            return "amap" if self._is_mainland_province(province_code) else self._global_provider
        if province_code:
            code = province_code.strip()
            if len(code) == 12 and code.isdigit():
                return "amap" if code[:2] not in _HK_MO_TW_PREFIXES else self._global_provider
            # Overseas province codes (``JP-13``) are not Chinese adcodes.
            return self._global_provider
        if lng is not None and lat is not None and is_in_mainland_china(lng, lat):
            return "amap"
        if lng is not None and lat is not None:
            return self._global_provider
        return "none"

    @staticmethod
    def _is_mainland_province(province_code: str | None) -> bool:
        code = (province_code or "").strip()
        return len(code) == 12 and code.isdigit() and code[:2] not in _HK_MO_TW_PREFIXES


__all__ = ["GeoResolveTool", "active_global_route_provider"]
