"""Geo and reverse-geocoding host services."""

from app.services.geo.amap_reverse_geocoder import AMapReverseGeocoder, AMapReverseGeocoderConfig
from app.services.geo.coordinate_transform import gcj02_to_wgs84, wgs84_to_gcj02
from app.services.geo.geo_region import is_in_gcj02_region, is_in_hong_kong_macao, is_in_mainland_china
from app.services.geo.global_map_config import (
    BoundedTtlCache,
    GeoapifyConfig,
    GlobalMapConfig,
    MapProviderError,
    TomTomConfig,
)
from app.services.geo.global_reverse_geocoder import (
    CompositeReverseGeocoder,
    GeoapifyReverseGeocoder,
    TomTomReverseGeocoder,
)

__all__ = [
    "AMapReverseGeocoder",
    "AMapReverseGeocoderConfig",
    "BoundedTtlCache",
    "CompositeReverseGeocoder",
    "GeoapifyConfig",
    "GeoapifyReverseGeocoder",
    "GlobalMapConfig",
    "MapProviderError",
    "TomTomConfig",
    "TomTomReverseGeocoder",
    "gcj02_to_wgs84",
    "is_in_gcj02_region",
    "is_in_hong_kong_macao",
    "is_in_mainland_china",
    "wgs84_to_gcj02",
]
