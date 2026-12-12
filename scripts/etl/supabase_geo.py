"""Coordinate conversion and geo-cache updates for Supabase sync."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.services.geo.coordinate_transform import gcj02_to_wgs84, wgs84_to_gcj02
from app.services.geo.geo_region import is_in_hong_kong_macao, is_in_mainland_china
from scripts.etl.supabase_artifacts import coerce_text, load_json, merged_source_id

_GCJ02 = "gcj02"
_WGS84 = "wgs84"


def _coerce_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not (-180 <= parsed <= 180):
        return None
    return parsed


def _valid_lng_lat(lng: float | None, lat: float | None) -> bool:
    return lng is not None and lat is not None and -180 <= lng <= 180 and -90 <= lat <= 90


def approximate_wgs84_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    """Backward-compatible wrapper: only mainland points receive the GCJ offset."""
    return wgs84_to_gcj02(lng, lat)


def approximate_gcj02_to_wgs84(lng: float, lat: float) -> tuple[float, float]:
    """Backward-compatible wrapper: mainland and Hong Kong/Macao are converted."""
    return gcj02_to_wgs84(lng, lat)


def _country(row: dict[str, Any]) -> str:
    return str(row.get("country_code") or "").strip().upper()


def _province_prefix(row: dict[str, Any]) -> str:
    return str(row.get("province_code") or "").strip()[:2]


# Reuse the backend's precise region predicates instead of a coarse lat/lng
# rectangle. AMap's HTTP conversion API only converts into GCJ-02 (no
# GCJ->WGS84) and does not cover Taiwan/overseas, so it cannot replace the
# global datum decision here.
def _is_mainland_coord(row: dict[str, Any], lng: float, lat: float) -> bool:
    country = _country(row)
    province_prefix = _province_prefix(row)
    if country == "CN":
        if province_prefix in {"71", "81", "82"}:
            return False
        if province_prefix:
            return True
        return is_in_mainland_china(lng, lat)
    if country:
        return False
    return is_in_mainland_china(lng, lat)


def _defaults_to_wgs84(row: dict[str, Any], lng: float, lat: float) -> bool:
    """Infer the stored datum when ``coord_system`` is absent.

    Mirrors the merge rule: mainland China and the SARs store GCJ-02; Taiwan
    and every other country store WGS-84.
    """
    country = _country(row)
    province_prefix = _province_prefix(row)
    if country == "CN":
        if province_prefix == "71":
            return True
        if province_prefix in {"81", "82"}:
            return False
        if province_prefix:
            return False
        return not (is_in_mainland_china(lng, lat) or is_in_hong_kong_macao(lng, lat))
    if country in {"HK", "MO"}:
        return False
    if country:
        return True
    return not (is_in_mainland_china(lng, lat) or is_in_hong_kong_macao(lng, lat))


def extract_shop_coordinates(row: dict[str, Any]) -> dict[str, float | None]:
    """Normalize coordinates without inventing a second datum.

    Runtime merged JSONL carries ``longitude_gcj02``/``longitude_wgs84``
    directly; public dataset rows (``datasets/arcades/arcades.jsonl``) carry
    single-pair ``longitude``/``latitude`` plus ``coord_system``.

    Mainland China and the SARs keep their stored GCJ-02 value; we do not
    derive a WGS-84 column for them (the runtime derives Hong Kong/Macao WGS-84
    when rendering). Taiwan and overseas rows keep WGS-84 and mirror it into
    GCJ-02 because the two systems are equivalent outside mainland China.
    """
    gcj_lng = _coerce_float(row.get("longitude_gcj02"))
    gcj_lat = _coerce_float(row.get("latitude_gcj02"))
    wgs_lng = _coerce_float(row.get("longitude_wgs84"))
    wgs_lat = _coerce_float(row.get("latitude_wgs84"))

    has_gcj = _valid_lng_lat(gcj_lng, gcj_lat)
    has_wgs = _valid_lng_lat(wgs_lng, wgs_lat)

    if has_gcj and has_wgs:
        return {
            "longitude_gcj02": gcj_lng,
            "latitude_gcj02": gcj_lat,
            "longitude_wgs84": wgs_lng,
            "latitude_wgs84": wgs_lat,
        }

    if has_gcj:
        # Preserve the GCJ-02 source; do not derive WGS-84 from it here.
        return {
            "longitude_gcj02": gcj_lng,
            "latitude_gcj02": gcj_lat,
            "longitude_wgs84": None,
            "latitude_wgs84": None,
        }

    if has_wgs:
        assert wgs_lng is not None and wgs_lat is not None
        if _is_mainland_coord(row, wgs_lng, wgs_lat):
            gcj_lng, gcj_lat = wgs84_to_gcj02(wgs_lng, wgs_lat)
        else:
            # Outside mainland China the two datums are equivalent; mirror
            # instead of applying the China-only offset.
            gcj_lng, gcj_lat = wgs_lng, wgs_lat
        return {
            "longitude_gcj02": gcj_lng,
            "latitude_gcj02": gcj_lat,
            "longitude_wgs84": wgs_lng,
            "latitude_wgs84": wgs_lat,
        }

    raw_lng = _coerce_float(row.get("longitude"))
    raw_lat = _coerce_float(row.get("latitude"))
    if not _valid_lng_lat(raw_lng, raw_lat):
        return {
            "longitude_gcj02": None,
            "latitude_gcj02": None,
            "longitude_wgs84": None,
            "latitude_wgs84": None,
        }

    assert raw_lng is not None and raw_lat is not None
    system = str(row.get("coord_system") or "").strip().lower()
    if system not in {_GCJ02, _WGS84}:
        system = _WGS84 if _defaults_to_wgs84(row, raw_lng, raw_lat) else _GCJ02

    if system == _WGS84:
        wgs_lng, wgs_lat = raw_lng, raw_lat
        if _is_mainland_coord(row, raw_lng, raw_lat):
            gcj_lng, gcj_lat = wgs84_to_gcj02(raw_lng, raw_lat)
        else:
            gcj_lng, gcj_lat = raw_lng, raw_lat
    else:
        gcj_lng, gcj_lat = raw_lng, raw_lat
        wgs_lng, wgs_lat = None, None

    return {
        "longitude_gcj02": gcj_lng,
        "latitude_gcj02": gcj_lat,
        "longitude_wgs84": wgs_lng,
        "latitude_wgs84": wgs_lat,
    }


def build_geo_update_from_shop(row: dict[str, Any]) -> dict[str, Any] | None:
    source = row.get("source")
    source_id = merged_source_id(row)
    if not isinstance(source, str) or not isinstance(source_id, int):
        return None
    coords = extract_shop_coordinates(row)
    gcj_lng = coords["longitude_gcj02"]
    gcj_lat = coords["latitude_gcj02"]
    wgs_lng = coords["longitude_wgs84"]
    wgs_lat = coords["latitude_wgs84"]
    payload: dict[str, Any] = {
        "source": source,
        "source_id": source_id,
    }
    if _valid_lng_lat(gcj_lng, gcj_lat):
        payload["longitude_gcj02"] = gcj_lng
        payload["latitude_gcj02"] = gcj_lat
    if _valid_lng_lat(wgs_lng, wgs_lat):
        payload["longitude_wgs84"] = wgs_lng
        payload["latitude_wgs84"] = wgs_lat
    if len(payload) <= 2:
        return None
    payload["geo_source"] = coerce_text(row.get("geo_source")) or "catalog"
    payload["geo_precision"] = coerce_text(row.get("geo_precision")) or "exact"
    return payload


def _geo_point_from_cache(value: object) -> tuple[float, float] | None:
    if not isinstance(value, dict):
        return None
    lng = _coerce_float(value.get("lng"))
    lat = _coerce_float(value.get("lat"))
    if not _valid_lng_lat(lng, lat):
        return None
    return lng, lat


def build_geo_update_from_cache_entry(entry: dict[str, Any]) -> dict[str, Any] | None:
    source_id = entry.get("source_id")
    if not isinstance(source_id, int):
        return None
    geo = entry.get("geo")
    if not isinstance(geo, dict):
        return None
    gcj = _geo_point_from_cache(geo.get("gcj02"))
    wgs = _geo_point_from_cache(geo.get("wgs84"))
    if gcj is None and wgs is None:
        return None

    payload: dict[str, Any] = {
        "source": "bemanicn",
        "source_id": source_id,
        "geo_source": coerce_text(geo.get("source")) or "geocode",
        "geo_precision": coerce_text(geo.get("precision")) or "approx",
    }
    if gcj is not None:
        payload["longitude_gcj02"] = gcj[0]
        payload["latitude_gcj02"] = gcj[1]
    if wgs is None and gcj is not None:
        wgs = approximate_gcj02_to_wgs84(gcj[0], gcj[1])
    if wgs is not None:
        payload["longitude_wgs84"] = wgs[0]
        payload["latitude_wgs84"] = wgs[1]
    return payload


def load_geo_cache_updates(path: Path | None) -> list[dict[str, Any]]:
    if path is None or not path.exists():
        return []
    payload = load_json(path)
    entries = payload.get("entries")
    if not isinstance(entries, dict):
        return []
    by_source_id: dict[int, dict[str, Any]] = {}
    for value in entries.values():
        if not isinstance(value, dict):
            continue
        update = build_geo_update_from_cache_entry(value)
        if update is not None:
            by_source_id[int(update["source_id"])] = update
    return list(by_source_id.values())


def merge_geo_updates(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, int], dict[str, Any]] = {}
    for group in groups:
        for update in group:
            source = update.get("source")
            source_id = update.get("source_id")
            if not isinstance(source, str) or not isinstance(source_id, int):
                continue
            merged[(source, source_id)] = update
    return list(merged.values())
