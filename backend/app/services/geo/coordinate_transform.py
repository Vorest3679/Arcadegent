"""Coordinate-system conversions used when calling Chinese map providers.

The GCJ-02 offset is applied in mainland China.  Hong Kong and Macao legacy
data may also carry GCJ-02 coordinates, so ``gcj02_to_wgs84`` accepts the wider
conversion region while ``wgs84_to_gcj02`` (browser GPS -> AMap) only converts
mainland coordinates.  See ``geo_region.py`` for the region predicates.
"""

from __future__ import annotations

import math

from app.services.geo.geo_region import is_in_gcj02_region, is_in_mainland_china

_EARTH_RADIUS = 6378245.0
_EE = 0.00669342162296594323


def _transform_lat(lng: float, lat: float) -> float:
    value = -100.0 + 2.0 * lng + 3.0 * lat + 0.2 * lat * lat + 0.1 * lng * lat + 0.2 * math.sqrt(abs(lng))
    value += (20.0 * math.sin(6.0 * lng * math.pi) + 20.0 * math.sin(2.0 * lng * math.pi)) * 2.0 / 3.0
    value += (20.0 * math.sin(lat * math.pi) + 40.0 * math.sin(lat / 3.0 * math.pi)) * 2.0 / 3.0
    return value + (160.0 * math.sin(lat / 12.0 * math.pi) + 320.0 * math.sin(lat * math.pi / 30.0)) * 2.0 / 3.0


def _transform_lng(lng: float, lat: float) -> float:
    value = 300.0 + lng + 2.0 * lat + 0.1 * lng * lng + 0.1 * lng * lat + 0.1 * math.sqrt(abs(lng))
    value += (20.0 * math.sin(6.0 * lng * math.pi) + 20.0 * math.sin(2.0 * lng * math.pi)) * 2.0 / 3.0
    value += (20.0 * math.sin(lng * math.pi) + 40.0 * math.sin(lng / 3.0 * math.pi)) * 2.0 / 3.0
    return value + (150.0 * math.sin(lng / 12.0 * math.pi) + 300.0 * math.sin(lng / 30.0 * math.pi)) * 2.0 / 3.0


def _wgs84_to_gcj02_unchecked(lng: float, lat: float) -> tuple[float, float]:
    d_lat = _transform_lat(lng - 105.0, lat - 35.0)
    d_lng = _transform_lng(lng - 105.0, lat - 35.0)
    rad_lat = lat / 180.0 * math.pi
    magic = 1 - _EE * math.sin(rad_lat) ** 2
    sqrt_magic = math.sqrt(magic)
    d_lat = (d_lat * 180.0) / ((_EARTH_RADIUS * (1 - _EE)) / (magic * sqrt_magic) * math.pi)
    d_lng = (d_lng * 180.0) / (_EARTH_RADIUS / sqrt_magic * math.cos(rad_lat) * math.pi)
    return lng + d_lng, lat + d_lat


def wgs84_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    """Convert browser GPS coordinates to the GCJ-02 system expected by AMap.

    Hong Kong, Macao, Taiwan and overseas coordinates are returned unchanged:
    they are rendered on the global WGS-84 engine.
    """
    if not is_in_mainland_china(lng, lat):
        return lng, lat
    return _wgs84_to_gcj02_unchecked(lng, lat)


def gcj02_to_wgs84(lng: float, lat: float) -> tuple[float, float]:
    """Approximate the WGS84 point corresponding to a GCJ-02 coordinate.

    Three fixed-point iterations converge to sub-meter accuracy.  Hong Kong
    and Macao are included because legacy shop rows may store GCJ-02 there.
    """
    if not is_in_gcj02_region(lng, lat):
        return lng, lat
    guess_lng, guess_lat = lng, lat
    for _ in range(3):
        converted_lng, converted_lat = _wgs84_to_gcj02_unchecked(guess_lng, guess_lat)
        guess_lng -= converted_lng - lng
        guess_lat -= converted_lat - lat
    return guess_lng, guess_lat


__all__ = ["gcj02_to_wgs84", "wgs84_to_gcj02"]
