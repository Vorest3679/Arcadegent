"""Mainland-China and GCJ-02 region predicates shared by map consumers.

Two different questions are answered here on purpose:

``is_in_mainland_china``
    Coarse coordinate fallback for map-engine selection when administrative
    metadata (``country_code`` / ``province_code``) is absent.  Hong Kong,
    Macao and Taiwan use WGS-84 and the global map engine.

``is_in_gcj02_region``
    Whether a coordinate may be expressed in GCJ-02.  Hong Kong and Macao
    store some legacy coordinates as GCJ-02, so ``gcj02_to_wgs84`` must still
    shift them.

The vertices below are a coarse engineering envelope for coordinate-system and
map-engine routing only (not a geographic/political map boundary).
"""

from __future__ import annotations

_LNG = 0
_LAT = 1

# Coarse outer envelope covering mainland China plus major coastal islands
# (Hainan, Xiamen, Pingtan, Nanri, Weitou, Zhoushan, Chongming, etc.) with a
# slight seaward buffer so mainland coastal cities are not misclassified.
_MAINLAND_ENVELOPE: tuple[tuple[float, float], ...] = (
    (135.2, 48.5), (133.5, 45.2), (131.3, 44.8), (131.0, 42.4), (129.6, 42.3),
    (128.0, 41.3), (126.1, 41.0), (124.4, 40.0), (124.2, 39.5), (122.9, 37.5),
    (123.2, 30.2), (121.6, 27.0), (120.2, 25.7), (119.95, 25.3), (119.2, 24.8),
    (118.7, 24.48), (118.20, 24.40), (117.5, 23.2),
    (115.0, 22.0), (113.5, 21.6), (111.5, 20.0), (111.3, 18.1), (108.4, 18.1),
    (108.0, 21.5), (106.7, 22.0), (105.5, 23.2), (102.2, 22.4), (101.2, 21.1),
    (99.9, 21.1), (98.7, 23.8), (97.4, 24.5), (98.5, 28.0), (95.5, 29.0),
    (91.5, 27.6), (88.8, 27.2), (88.0, 28.0), (85.0, 28.5), (81.0, 30.2),
    (78.8, 32.5), (78.0, 35.4), (75.0, 37.0), (73.4, 39.5), (75.5, 40.5),
    (80.0, 42.0), (80.0, 45.0), (83.0, 47.2), (87.5, 49.2), (90.5, 47.5),
    (91.0, 45.0), (96.0, 43.0), (101.5, 42.5), (104.5, 41.6), (110.5, 42.8),
    (112.0, 45.0), (116.0, 45.5), (115.5, 47.8), (116.5, 49.8), (120.5, 53.6),
    (126.5, 53.2), (130.5, 48.0),
)

_MAINLAND_BBOX = (
    min(point[_LNG] for point in _MAINLAND_ENVELOPE),
    min(point[_LAT] for point in _MAINLAND_ENVELOPE),
    max(point[_LNG] for point in _MAINLAND_ENVELOPE),
    max(point[_LAT] for point in _MAINLAND_ENVELOPE),
)

# Exclusion rings for Hong Kong and Macao (global engine, legacy GCJ-02 shift).
_HONG_KONG_RING: tuple[tuple[float, float], ...] = (
    (113.82, 22.14), (114.48, 22.14), (114.48, 22.46),
    (114.23, 22.548), (114.12, 22.525), (114.07, 22.515),
    (113.99, 22.470), (113.86, 22.420), (113.82, 22.30),
)
_MACAO_RING: tuple[tuple[float, float], ...] = (
    (113.526, 22.182), (113.548, 22.178), (113.548, 22.105),
    (113.600, 22.105), (113.600, 22.215), (113.526, 22.215),
)

# Tilted polygon for Taiwan main island (avoids encroaching on Fujian's
# Pingtan / Nanri islands) plus separate boxes for Penghu, Kinmen and Matsu.
_TAIWAN_MAIN_RING: tuple[tuple[float, float], ...] = (
    (120.00, 21.80), (122.20, 21.80), (122.20, 25.35),
    (121.30, 25.35), (120.75, 24.85), (119.95, 23.60), (119.95, 22.50),
)
_TAIWAN_OUTLYING_BOXES: tuple[tuple[float, float, float, float], ...] = (
    (119.30, 23.18, 119.72, 23.80),  # Penghu
    (118.21, 24.38, 118.49, 24.54),  # Kinmen
    (119.90, 25.95, 120.55, 26.42),  # Matsu
)


def _point_in_ring(lng: float, lat: float, ring: tuple[tuple[float, float], ...]) -> bool:
    inside = False
    previous_lng, previous_lat = ring[-1]
    for current_lng, current_lat in ring:
        crosses_latitude = (current_lat > lat) != (previous_lat > lat)
        if crosses_latitude:
            boundary_lng = (previous_lng - current_lng) * (lat - current_lat) / (
                previous_lat - current_lat
            ) + current_lng
            if lng < boundary_lng:
                inside = not inside
        previous_lng, previous_lat = current_lng, current_lat
    return inside


def _in_taiwan_region(lng: float, lat: float) -> bool:
    if _point_in_ring(lng, lat, _TAIWAN_MAIN_RING):
        return True
    return any(
        min_lng <= lng <= max_lng and min_lat <= lat <= max_lat
        for min_lng, min_lat, max_lng, max_lat in _TAIWAN_OUTLYING_BOXES
    )


def is_in_hong_kong_macao(lng: float, lat: float) -> bool:
    """Return whether the point falls inside the Hong Kong or Macao exclusion rings."""
    return _point_in_ring(lng, lat, _HONG_KONG_RING) or _point_in_ring(lng, lat, _MACAO_RING)


def is_in_mainland_china(lng: float, lat: float) -> bool:
    """Return whether the point falls inside the mainland China routing envelope."""
    min_lng, min_lat, max_lng, max_lat = _MAINLAND_BBOX
    if not (min_lng <= lng <= max_lng and min_lat <= lat <= max_lat):
        return False
    if is_in_hong_kong_macao(lng, lat) or _in_taiwan_region(lng, lat):
        return False
    return _point_in_ring(lng, lat, _MAINLAND_ENVELOPE)


def is_in_gcj02_region(lng: float, lat: float) -> bool:
    """Return whether a coordinate may carry the GCJ-02 offset."""
    return is_in_mainland_china(lng, lat) or is_in_hong_kong_macao(lng, lat)


__all__ = [
    "is_in_gcj02_region",
    "is_in_hong_kong_macao",
    "is_in_mainland_china",
]
