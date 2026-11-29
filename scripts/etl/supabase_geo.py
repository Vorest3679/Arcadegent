"""Coordinate conversion and geo-cache updates for Supabase sync."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from scripts.etl.supabase_artifacts import coerce_text, load_json, merged_source_id

EARTH_A = 6378245.0
EARTH_EE = 0.006693421622965943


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


def _is_in_mainland_china(lng: float, lat: float) -> bool:
    return 72.004 <= lng <= 137.8347 and 0.8293 <= lat <= 55.8271


def _transform_lat(lng: float, lat: float) -> float:
    result = -100.0 + 2.0 * lng + 3.0 * lat + 0.2 * lat * lat + 0.1 * lng * lat + 0.2 * abs(lng) ** 0.5
    result += ((20.0 * math.sin(6.0 * lng * math.pi) + 20.0 * math.sin(2.0 * lng * math.pi)) * 2.0) / 3.0
    result += ((20.0 * math.sin(lat * math.pi) + 40.0 * math.sin((lat / 3.0) * math.pi)) * 2.0) / 3.0
    result += ((160.0 * math.sin((lat / 12.0) * math.pi) + 320.0 * math.sin((lat * math.pi) / 30.0)) * 2.0) / 3.0
    return result


def _transform_lng(lng: float, lat: float) -> float:
    result = 300.0 + lng + 2.0 * lat + 0.1 * lng * lng + 0.1 * lng * lat + 0.1 * abs(lng) ** 0.5
    result += ((20.0 * math.sin(6.0 * lng * math.pi) + 20.0 * math.sin(2.0 * lng * math.pi)) * 2.0) / 3.0
    result += ((20.0 * math.sin(lng * math.pi) + 40.0 * math.sin((lng / 3.0) * math.pi)) * 2.0) / 3.0
    result += ((150.0 * math.sin((lng / 12.0) * math.pi) + 300.0 * math.sin((lng / 30.0) * math.pi)) * 2.0) / 3.0
    return result


def approximate_wgs84_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    if not _is_in_mainland_china(lng, lat):
        return lng, lat
    d_lat = _transform_lat(lng - 105.0, lat - 35.0)
    d_lng = _transform_lng(lng - 105.0, lat - 35.0)
    rad_lat = (lat / 180.0) * math.pi
    magic = math.sin(rad_lat)
    magic = 1 - EARTH_EE * magic * magic
    sqrt_magic = math.sqrt(magic)
    d_lat = (d_lat * 180.0) / (((EARTH_A * (1 - EARTH_EE)) / (magic * sqrt_magic)) * math.pi)
    d_lng = (d_lng * 180.0) / ((EARTH_A / sqrt_magic) * math.cos(rad_lat) * math.pi)
    return lng + d_lng, lat + d_lat


def approximate_gcj02_to_wgs84(lng: float, lat: float) -> tuple[float, float]:
    if not _is_in_mainland_china(lng, lat):
        return lng, lat
    guess_lng, guess_lat = lng, lat
    for _ in range(3):
        converted_lng, converted_lat = approximate_wgs84_to_gcj02(guess_lng, guess_lat)
        guess_lng -= converted_lng - lng
        guess_lat -= converted_lat - lat
    return guess_lng, guess_lat


def build_geo_update_from_shop(row: dict[str, Any]) -> dict[str, Any] | None:
    source = row.get("source")
    source_id = merged_source_id(row)
    if not isinstance(source, str) or not isinstance(source_id, int):
        return None
    gcj_lng = _coerce_float(row.get("longitude_gcj02"))
    gcj_lat = _coerce_float(row.get("latitude_gcj02"))
    wgs_lng = _coerce_float(row.get("longitude_wgs84"))
    wgs_lat = _coerce_float(row.get("latitude_wgs84"))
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
