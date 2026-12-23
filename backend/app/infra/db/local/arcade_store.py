"""Data layer: local JSONL-backed read store for fast query and region lookups."""

from __future__ import annotations

import heapq
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app.infra.db.identity import shop_id_of
from app.services.geo.coordinate_transform import gcj02_to_wgs84, wgs84_to_gcj02


@dataclass(frozen=True)
class LoadStats:
    """Basic diagnostics collected while loading source JSONL."""

    total_lines: int
    loaded_rows: int
    bad_lines: int


@dataclass(frozen=True)
class _ShopSearchIndex:
    """Precomputed normalized fields for one shop row without mutating row payloads."""

    row: dict[str, Any]
    shop_id: int
    updated_at: str
    country_code_norm: str
    province_code: str
    city_code: str
    county_code: str
    province_name_norm: str
    city_name_norm: str
    county_name_norm: str
    arcade_count: int
    search_blob: str
    shop_name_blob: str
    title_quantities: dict[str, int]
    wgs84_coords: tuple[float, float] | None
    gcj02_coords: tuple[float, float] | None
    wgs84_xyz: tuple[float, float, float] | None
    gcj02_xyz: tuple[float, float, float] | None


def _as_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_title(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": _as_int(raw.get("id")),
        "title_id": raw.get("title_id"),
        "title_name": raw.get("title_name"),
        "quantity": _as_int(raw.get("quantity")),
        "version": raw.get("version"),
        "coin": raw.get("coin"),
        "eacoin": raw.get("eacoin"),
        "comment": raw.get("comment"),
    }


def _region_path_names(shop: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for item in shop.get("region_path") or []:
        if isinstance(item, dict):
            names.extend(str(item.get(key) or "") for key in ("name_zh", "name_en"))
    return names


def _build_search_blob(shop: dict[str, Any]) -> str:
    chunks: list[str] = [
        str(shop.get("name") or ""),
        str(shop.get("name_pinyin") or ""),
        str(shop.get("address") or ""),
        str(shop.get("transport") or ""),
        str(shop.get("comment") or ""),
    ]
    country_code = str(shop.get("country_code") or "")
    if country_code:
        chunks.append(country_code)
    chunks.extend(
        [
            str(shop.get("province_name") or ""),
            str(shop.get("city_name") or ""),
            str(shop.get("county_name") or ""),
            str(shop.get("province_code") or ""),
            str(shop.get("city_code") or ""),
            str(shop.get("county_code") or ""),
            *_region_path_names(shop),
        ]
    )
    for item in shop.get("arcades", []):
        chunks.append(str(item.get("title_name") or ""))
        chunks.append(str(item.get("version") or ""))
        chunks.append(str(item.get("comment") or ""))
    return " ".join(chunks).lower()


def _build_shop_name_search_blob(shop: dict[str, Any]) -> str:
    chunks: list[str] = [
        str(shop.get("name") or ""),
        str(shop.get("name_pinyin") or ""),
    ]
    return " ".join(chunks).lower()


def _keyword_terms(keyword: str | None) -> list[str]:
    if not keyword:
        return []
    normalized = keyword.strip().lower()
    if not normalized:
        return []
    parts = [
        term.strip()
        for term in re.split(r"[\s,.;!?|/\\，。；！？、]+", normalized)
        if term.strip()
    ]
    if not parts:
        return []
    # Keep term order while deduplicating to preserve matching signal.
    deduped = list(dict.fromkeys(parts))
    return deduped


_SORT_BY_VALUES = {"default", "updated_at", "id", "arcade_count", "title_quantity", "distance"}
_SORT_ORDER_VALUES = {"asc", "desc"}
_COORD_SYSTEM_VALUES = {"wgs84", "gcj02"}


def _normalize_country_code(value: str | None) -> str:
    if not value:
        return "CN"
    cleaned = str(value).strip().upper()
    return cleaned or "CN"


def _normalize_title_name(value: str | None) -> str:
    if not value:
        return ""
    text = str(value).strip().lower()
    text = re.sub(r"[\s_\-./()（）·'’\"]+", "", text)
    if not text:
        return ""
    if "舞萌" in text or text.startswith("maimai"):
        return "maimai"
    if text.startswith("soundvoltex") or text in {"sdvx", "音律炫动"}:
        return "sdvx"
    if text.startswith("chunithm") or "中二节奏" in text:
        return "chunithm"
    if text in {"音击", "音击手台", "ongeki", "オンゲキ"} or text.startswith("ongeki"):
        return "ongeki"
    if text.startswith("太鼓") or text in {"taiko", "taikonotatsujin", "wadaikomaster"}:
        return "taiko"
    if text.startswith("gitadora") or text in {
        "gddrummania",
        "gdguitarfreaks",
        "drummania",
        "guitarfreaks",
    }:
        return "gitadora"
    if (
        text in {"dancedancerevolution", "ddr", "dance", "dancing", "dancingstage"}
        or text.startswith("dancedancerevolution")
        or text.startswith("dancingstage")
    ):
        return "ddr"
    if text in {"pumpitup", "piu", "泵动巅峰"}:
        return "pumpitup"
    if text in {"beatmaniaiidx", "iidx"} or text.startswith("beatmaniaiidx"):
        return "beatmaniaiidx"
    if text in {"jubeat", "jubeat音乐魔方", "ubeat", "乐动魔方"}:
        return "jubeat"
    if text in {"popnmusic", "popn"}:
        return "popnmusic"
    if "projectdiva" in text:
        return "projectdiva"
    if text in {"groovecoaster", "音炫轨道"}:
        return "groovecoaster"
    if text in {"wacca", "华卡音舞"}:
        return "wacca"
    if text in {"nostalgia", "ノスタルジア"}:
        return "nostalgia"
    if text in {"reflecbeat", "rb"}:
        return "reflecbeat"
    if text.startswith("舞立方") or text in {"dance3evo", "dance³evo"}:
        return "dance3evo"
    return text


def _title_quantity(row: dict[str, Any], title_name_norm: str) -> int:
    if not title_name_norm:
        return 0
    total = 0
    for item in row.get("arcades") or []:
        if not isinstance(item, dict):
            continue
        if _normalize_title_name(item.get("title_name")) != title_name_norm:
            continue
        total += int(_as_int(item.get("quantity")) or 0)
    return total


def _has_title(row: dict[str, Any], title_name_norm: str) -> bool:
    if not title_name_norm:
        return True
    for item in row.get("arcades") or []:
        if not isinstance(item, dict):
            continue
        if _normalize_title_name(item.get("title_name")) == title_name_norm:
            return True
    return False


def _valid_lng_lat(lng: float | None, lat: float | None) -> bool:
    return lng is not None and lat is not None and -180 <= lng <= 180 and -90 <= lat <= 90


def _coordinate_fields(raw: dict[str, Any]) -> dict[str, float | None]:
    """Normalize split and single-pair coordinates into the runtime shape.

    Runtime JSONL uses ``longitude_gcj02``/``longitude_wgs84``; the published
    dataset uses ``longitude``/``latitude`` plus ``coord_system``.  The local
    store always exposes the split fields so the rest of the application keeps
    one coordinate contract.
    """
    fields: dict[str, float | None] = {
        "longitude_gcj02": None,
        "latitude_gcj02": None,
        "longitude_wgs84": None,
        "latitude_wgs84": None,
    }
    for system in ("gcj02", "wgs84"):
        lng = _as_float(raw.get(f"longitude_{system}"))
        lat = _as_float(raw.get(f"latitude_{system}"))
        if _valid_lng_lat(lng, lat):
            fields[f"longitude_{system}"] = lng
            fields[f"latitude_{system}"] = lat

    embedded = raw.get("geo")
    if isinstance(embedded, dict):
        for system in ("gcj02", "wgs84"):
            point = embedded.get(system)
            if not isinstance(point, dict):
                continue
            lng = _as_float(point.get("lng"))
            lat = _as_float(point.get("lat"))
            if _valid_lng_lat(lng, lat) and fields[f"longitude_{system}"] is None:
                fields[f"longitude_{system}"] = lng
                fields[f"latitude_{system}"] = lat

    lng = _as_float(raw.get("longitude"))
    lat = _as_float(raw.get("latitude"))
    if _valid_lng_lat(lng, lat):
        system = str(raw.get("coord_system") or "").strip().lower()
        if system not in _COORD_SYSTEM_VALUES:
            country = str(raw.get("country_code") or "CN").strip().upper()
            province_prefix = str(raw.get("province_code") or "")[:2]
            if country == "CN" and province_prefix not in {"71", "81", "82"}:
                system = "gcj02"
            else:
                system = "wgs84"
        if fields[f"longitude_{system}"] is None:
            fields[f"longitude_{system}"] = lng
            fields[f"latitude_{system}"] = lat
    return fields


def _haversine_meters(origin_lng: float, origin_lat: float, dest_lng: float, dest_lat: float) -> float:
    radius_m = 6371000.0
    lat1 = math.radians(origin_lat)
    lat2 = math.radians(dest_lat)
    d_lat = lat2 - lat1
    d_lng = math.radians(dest_lng - origin_lng)
    x = math.sin(d_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(d_lng / 2) ** 2
    c = 2 * math.atan2(math.sqrt(x), math.sqrt(max(1e-12, 1 - x)))
    return radius_m * c


def _unit_xyz(lng: float, lat: float) -> tuple[float, float, float]:
    lat_r = math.radians(lat)
    lng_r = math.radians(lng)
    cos_lat = math.cos(lat_r)
    return (cos_lat * math.cos(lng_r), cos_lat * math.sin(lng_r), math.sin(lat_r))


def _row_coordinates(row: dict[str, Any], coord_system: str) -> tuple[float, float] | None:
    preferred = coord_system if coord_system in _COORD_SYSTEM_VALUES else "wgs84"
    fallbacks = (preferred, "gcj02" if preferred == "wgs84" else "wgs84")
    for system in fallbacks:
        lng = _as_float(row.get(f"longitude_{system}"))
        lat = _as_float(row.get(f"latitude_{system}"))
        if _valid_lng_lat(lng, lat):
            if system == preferred:
                return lng, lat
            return gcj02_to_wgs84(lng, lat) if system == "gcj02" else wgs84_to_gcj02(lng, lat)
    # Public dataset rows use one ``longitude``/``latitude`` pair plus a
    # ``coord_system`` marker instead of the runtime's split columns.
    generic_system = str(row.get("coord_system") or "").strip().lower()
    if generic_system in _COORD_SYSTEM_VALUES:
        lng = _as_float(row.get("longitude"))
        lat = _as_float(row.get("latitude"))
        if _valid_lng_lat(lng, lat):
            if generic_system == preferred:
                return lng, lat
            return gcj02_to_wgs84(lng, lat) if generic_system == "gcj02" else wgs84_to_gcj02(lng, lat)
    return None


def _distance_sorted_shops(
    items: list[dict[str, Any]],
    *,
    sort_order: Literal["asc", "desc"] | str,
    origin_lng: float | None,
    origin_lat: float | None,
    origin_coord_system: str | None,
) -> list[dict[str, Any]]:
    if not _valid_lng_lat(origin_lng, origin_lat):
        return items

    coord_system = (origin_coord_system or "wgs84").strip().lower()
    if coord_system not in _COORD_SYSTEM_VALUES:
        coord_system = "wgs84"
    reverse_distance = (sort_order or "asc").strip().lower() == "desc"

    decorated: list[tuple[float | None, dict[str, Any]]] = []
    for row in items:
        coords = _row_coordinates(row, coord_system)
        if coords is None:
            decorated.append((None, row))
            continue
        distance_m = _haversine_meters(origin_lng, origin_lat, coords[0], coords[1])
        payload = dict(row)
        payload["distance_m"] = int(round(distance_m))
        decorated.append((distance_m, payload))

    def sort_key(item: tuple[float | None, dict[str, Any]]) -> tuple[bool, float, int]:
        distance_m, row = item
        if distance_m is None:
            distance_value = math.inf
        else:
            distance_value = -distance_m if reverse_distance else distance_m
        return (
            distance_m is None,
            distance_value,
            int(row.get("id") or 0),
        )

    return [row for _, row in sorted(decorated, key=sort_key)]


def _sort_shops(
    items: list[dict[str, Any]],
    *,
    sort_by: str,
    sort_order: Literal["asc", "desc"] | str,
    sort_title_name: str | None,
    origin_lng: float | None,
    origin_lat: float | None,
    origin_coord_system: str | None,
) -> list[dict[str, Any]]:
    normalized_by = (sort_by or "default").strip().lower()
    if normalized_by == "source_id":  # legacy API spelling
        normalized_by = "id"
    if normalized_by not in _SORT_BY_VALUES:
        normalized_by = "default"

    normalized_order = (sort_order or "desc").strip().lower()
    if normalized_order not in _SORT_ORDER_VALUES:
        normalized_order = "desc"
    reverse = normalized_order == "desc"

    if normalized_by == "default":
        return items

    if normalized_by == "distance":
        return _distance_sorted_shops(
            items,
            sort_order=normalized_order,
            origin_lng=origin_lng,
            origin_lat=origin_lat,
            origin_coord_system=origin_coord_system,
        )

    if normalized_by == "title_quantity":
        title_name_norm = _normalize_title_name(sort_title_name)
        if not title_name_norm:
            return items
        return sorted(
            items,
            key=lambda row: (
                _title_quantity(row, title_name_norm),
                str(row.get("updated_at") or ""),
                int(row.get("id") or 0),
            ),
            reverse=reverse,
        )

    if normalized_by == "arcade_count":
        return sorted(
            items,
            key=lambda row: (
                int(row.get("arcade_count") or 0),
                str(row.get("updated_at") or ""),
                int(row.get("id") or 0),
            ),
            reverse=reverse,
        )

    if normalized_by == "updated_at":
        return sorted(
            items,
            key=lambda row: (
                str(row.get("updated_at") or ""),
                int(row.get("id") or 0),
            ),
            reverse=reverse,
        )

    return sorted(
        items,
        key=lambda row: int(row.get("id") or 0),
        reverse=reverse,
    )


def _normalize_region_name(value: str | None) -> str:
    if not value:
        return ""
    text = re.sub(r"\s+", "", str(value).strip().lower())
    if not text:
        return ""
    suffixes = (
        "特别行政区",
        "自治区",
        "自治州",
        "自治县",
        "地区",
        "省",
        "市",
        "区",
        "县",
        "州",
        "盟",
    )
    changed = True
    while changed and text:
        changed = False
        for suffix in suffixes:
            if text.endswith(suffix):
                text = text[: -len(suffix)]
                changed = True
                break
    return text


class LocalArcadeStore:
    """Read-optimized in-memory store built from the configured arcade JSONL."""

    regions_in_memory = True

    def __init__(self, shops: list[dict[str, Any]], stats: LoadStats) -> None:
        self._shops = shops
        self._stats = stats
        self._by_id: dict[int, dict[str, Any]] = {}
        self._search_index: list[_ShopSearchIndex] = []
        for item in shops:
            shop_id = int(item["id"])
            if shop_id in self._by_id:
                raise ValueError(f"duplicate arcade id: {shop_id}")
            self._by_id[shop_id] = item
            title_quantities: dict[str, int] = {}
            for arcade in item.get("arcades") or []:
                if not isinstance(arcade, dict):
                    continue
                norm = _normalize_title_name(arcade.get("title_name"))
                if not norm:
                    continue
                title_quantities[norm] = title_quantities.get(norm, 0) + int(_as_int(arcade.get("quantity")) or 0)
            wgs84_coords = _row_coordinates(item, "wgs84")
            gcj02_coords = _row_coordinates(item, "gcj02")
            self._search_index.append(
                _ShopSearchIndex(
                    row=item,
                    shop_id=shop_id,
                    updated_at=str(item.get("updated_at") or ""),
                    country_code_norm=_normalize_country_code(item.get("country_code")),
                    province_code=str(item.get("province_code") or ""),
                    city_code=str(item.get("city_code") or ""),
                    county_code=str(item.get("county_code") or ""),
                    province_name_norm=_normalize_region_name(str(item.get("province_name") or "")),
                    city_name_norm=_normalize_region_name(str(item.get("city_name") or "")),
                    county_name_norm=_normalize_region_name(str(item.get("county_name") or "")),
                    arcade_count=int(item.get("arcade_count") or 0),
                    search_blob=str(item.get("_search_blob") or _build_search_blob(item)),
                    shop_name_blob=_build_shop_name_search_blob(item),
                    title_quantities=title_quantities,
                    wgs84_coords=wgs84_coords,
                    gcj02_coords=gcj02_coords,
                    wgs84_xyz=_unit_xyz(*wgs84_coords) if wgs84_coords is not None else None,
                    gcj02_xyz=_unit_xyz(*gcj02_coords) if gcj02_coords is not None else None,
                )
            )
        self._countries = self._build_country_index(shops)
        self._provinces_by_country = self._build_province_index(shops)
        self._cities_by_province = self._build_city_index(shops)
        self._cities_by_country = self._build_country_city_index(shops)
        self._counties = self._build_county_index(shops)

    @classmethod
    def from_jsonl(cls, path: Path) -> "LocalArcadeStore":
        if not path.exists():
            raise FileNotFoundError(
                f"Arcade data file not found: {path}. "
                "Set ARCADE_DATA_JSONL to an existing JSONL file "
                "(default: datasets/arcades/arcades.jsonl), "
                "or set ARCADE_DATA_SOURCE=supabase with SUPABASE_URL and SUPABASE_ANON_KEY."
            )

        shops: list[dict[str, Any]] = []
        bad_lines = 0
        total = 0

        with path.open("r", encoding="utf-8") as handle:
            for idx, line in enumerate(handle, start=1):
                total += 1
                raw_line = line.strip()
                if not raw_line:
                    bad_lines += 1
                    continue
                try:
                    payload = json.loads(raw_line)
                except json.JSONDecodeError:
                    bad_lines += 1
                    continue
                normalized = cls._normalize_shop(payload)
                if normalized is None:
                    bad_lines += 1
                    continue
                normalized["_search_blob"] = _build_search_blob(normalized)
                normalized["_load_line"] = idx
                shops.append(normalized)

        # Later lines win on duplicate ids, like a re-applied upsert.
        deduped: dict[int, dict[str, Any]] = {}
        for row in shops:
            shop_id = int(row["id"])
            if shop_id in deduped:
                bad_lines += 1
            deduped[shop_id] = row
        shops = list(deduped.values())

        with_updated = [row for row in shops if row.get("updated_at")]
        without_updated = [row for row in shops if not row.get("updated_at")]
        with_updated.sort(
            key=lambda item: (str(item.get("updated_at")), item["id"]),
            reverse=True,
        )
        without_updated.sort(key=lambda item: item["id"])
        ordered = with_updated + without_updated

        return cls(
            ordered,
            stats=LoadStats(total_lines=total, loaded_rows=len(ordered), bad_lines=bad_lines),
        )

    @staticmethod
    def _normalize_shop(raw: dict[str, Any]) -> dict[str, Any] | None:
        if raw.get("source") in (None, "") or raw.get("name") in (None, ""):
            return None

        shop_id = shop_id_of(raw)
        if shop_id is None:
            return None

        raw_arcades = raw.get("arcades", [])
        arcades: list[dict[str, Any]] = []
        if isinstance(raw_arcades, list):
            for item in raw_arcades:
                if isinstance(item, dict):
                    arcades.append(_normalize_title(item))

        source = str(raw.get("source"))
        opening_hours = raw.get("opening_hours")
        region_path = raw.get("region_path")
        result = {
            "id": shop_id,
            "source": source,
            "country_code": raw.get("country_code"),
            "region_path": [item for item in region_path if isinstance(item, dict)]
            if isinstance(region_path, list)
            else [],
            "opening_hours": [item for item in opening_hours if isinstance(item, dict)]
            if isinstance(opening_hours, list)
            else None,
            "name": str(raw.get("name")),
            "name_pinyin": raw.get("name_pinyin"),
            "address": raw.get("address"),
            "transport": raw.get("transport"),
            "url": raw.get("url"),
            "comment": raw.get("comment"),
            "province_code": raw.get("province_code"),
            "province_name": raw.get("province_name"),
            "city_code": raw.get("city_code"),
            "city_name": raw.get("city_name"),
            "county_code": raw.get("county_code"),
            "county_name": raw.get("county_name"),
            "status": raw.get("status"),
            "type": raw.get("type"),
            "pay_type": raw.get("pay_type"),
            "locked": raw.get("locked"),
            "ea_status": raw.get("ea_status"),
            "price": raw.get("price"),
            "start_time": raw.get("start_time"),
            "end_time": raw.get("end_time"),
            "fav_count": _as_int(raw.get("fav_count")),
            "created_at": raw.get("created_at"),
            "updated_at": raw.get("updated_at"),
            "option1": raw.get("option1"),
            "option2": raw.get("option2"),
            "option3": raw.get("option3"),
            "option4": raw.get("option4"),
            "option5": raw.get("option5"),
            "collab": raw.get("collab"),
            "image_thumb": raw.get("image_thumb"),
            "events": raw.get("events") if isinstance(raw.get("events"), list) else [],
            "arcades": arcades,
            "arcade_count": len(arcades),
            **_coordinate_fields(raw),
            # Keep the upstream payload for diagnostics, without identity/link refs.
            "raw": {
                key: value
                for key, value in raw.items()
                if key not in {"id", "source_id", "source_url", "sources", "shop_key"}
            },
        }
        return result

    @staticmethod
    def _country_names_from_row(row: dict[str, Any], code: str) -> tuple[str, str | None]:
        for node in row.get("region_path") or []:
            if not isinstance(node, dict):
                continue
            if node.get("level") == "country" or str(node.get("id") or "").upper() == code:
                zh = str(node.get("name_zh") or "").strip()
                en = str(node.get("name_en") or "").strip() or None
                if zh:
                    return zh, en
                if en:
                    return en, en
        if code == "CN":
            return "中国", "China"
        return code, None

    @staticmethod
    def _build_country_index(shops: list[dict[str, Any]]) -> list[dict[str, Any]]:
        counts: dict[str, int] = {}
        names_zh: dict[str, str] = {}
        names_en: dict[str, str | None] = {}
        for row in shops:
            code = _normalize_country_code(row.get("country_code"))
            counts[code] = counts.get(code, 0) + 1
            if code not in names_zh or names_zh[code] == code:
                zh, en = LocalArcadeStore._country_names_from_row(row, code)
                names_zh[code] = zh
                if en:
                    names_en[code] = en
                else:
                    names_en.setdefault(code, None)
        return [
            {
                "code": code,
                "name": names_zh[code],
                "name_en": names_en.get(code),
                "count": counts[code],
            }
            for code in sorted(counts.keys(), key=lambda c: (-counts[c], c))
        ]

    @staticmethod
    def _build_province_index(shops: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        names_by_country: dict[str, dict[str, str]] = {}
        counts_by_country: dict[str, dict[str, int]] = {}
        for row in shops:
            country = _normalize_country_code(row.get("country_code"))
            code = row.get("province_code")
            name = row.get("province_name")
            if not code or not name:
                continue
            p_code = str(code)
            names_by_country.setdefault(country, {})[p_code] = str(name)
            c_counts = counts_by_country.setdefault(country, {})
            c_counts[p_code] = c_counts.get(p_code, 0) + 1
        result: dict[str, list[dict[str, Any]]] = {}
        for country, entries in names_by_country.items():
            c_counts = counts_by_country[country]
            if country == "CN":
                ordered_codes = sorted(entries.keys())
            else:
                ordered_codes = sorted(entries.keys(), key=lambda k: (-c_counts[k], entries[k], k))
            result[country] = [
                {"code": k, "name": entries[k], "count": c_counts[k]}
                for k in ordered_codes
            ]
        return result

    @staticmethod
    def _build_city_index(shops: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        names_by_province: dict[str, dict[str, str]] = {}
        counts_by_province: dict[str, dict[str, int]] = {}
        country_by_province: dict[str, str] = {}
        for row in shops:
            p_code = row.get("province_code")
            c_code = row.get("city_code")
            c_name = row.get("city_name")
            if not p_code or not c_code or not c_name:
                continue
            p_key = str(p_code)
            c_key = str(c_code)
            country_by_province.setdefault(p_key, _normalize_country_code(row.get("country_code")))
            names_by_province.setdefault(p_key, {})[c_key] = str(c_name)
            p_counts = counts_by_province.setdefault(p_key, {})
            p_counts[c_key] = p_counts.get(c_key, 0) + 1
        result: dict[str, list[dict[str, Any]]] = {}
        for province_code, entries in names_by_province.items():
            p_counts = counts_by_province[province_code]
            if country_by_province.get(province_code) == "CN":
                ordered_codes = sorted(entries.keys())
            else:
                ordered_codes = sorted(entries.keys(), key=lambda k: (-p_counts[k], entries[k], k))
            result[province_code] = [
                {"code": k, "name": entries[k], "count": p_counts[k]}
                for k in ordered_codes
            ]
        return result

    @staticmethod
    def _build_country_city_index(shops: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        names_by_country: dict[str, dict[str, str]] = {}
        counts_by_country: dict[str, dict[str, int]] = {}
        for row in shops:
            country = _normalize_country_code(row.get("country_code"))
            c_code = row.get("city_code")
            c_name = row.get("city_name")
            if not c_code or not c_name:
                continue
            c_key = str(c_code)
            names_by_country.setdefault(country, {})[c_key] = str(c_name)
            c_counts = counts_by_country.setdefault(country, {})
            c_counts[c_key] = c_counts.get(c_key, 0) + 1
        result: dict[str, list[dict[str, Any]]] = {}
        for country, entries in names_by_country.items():
            c_counts = counts_by_country[country]
            ordered_codes = sorted(entries.keys(), key=lambda k: (-c_counts[k], entries[k], k))
            result[country] = [
                {"code": k, "name": entries[k], "count": c_counts[k]}
                for k in ordered_codes
            ]
        return result

    @staticmethod
    def _build_county_index(shops: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        names_by_city: dict[str, dict[str, str]] = {}
        counts_by_city: dict[str, dict[str, int]] = {}
        for row in shops:
            c_code = row.get("city_code")
            ct_code = row.get("county_code")
            ct_name = row.get("county_name")
            if not c_code or not ct_code or not ct_name:
                continue
            c_key = str(c_code)
            ct_key = str(ct_code)
            names_by_city.setdefault(c_key, {})[ct_key] = str(ct_name)
            c_counts = counts_by_city.setdefault(c_key, {})
            c_counts[ct_key] = c_counts.get(ct_key, 0) + 1
        result: dict[str, list[dict[str, Any]]] = {}
        for city_code, entries in names_by_city.items():
            c_counts = counts_by_city[city_code]
            result[city_code] = [
                {"code": k, "name": entries[k], "count": c_counts[k]}
                for k in sorted(entries.keys())
            ]
        return result

    def health(self) -> dict[str, Any]:
        """Expose basic load/quality stats for health endpoint."""
        return {
            "backend": "jsonl",
            "total_lines": self._stats.total_lines,
            "loaded_rows": self._stats.loaded_rows,
            "bad_lines": self._stats.bad_lines,
        }

    def list_shops(
        self,
        *,
        keyword: str | None,
        province_code: str | None,
        city_code: str | None,
        county_code: str | None,
        has_arcades: bool | None,
        page: int,
        page_size: int,
        country_code: str | None = None,
        shop_name: str | None = None,
        title_name: str | None = None,
        province_name: str | None = None,
        city_name: str | None = None,
        county_name: str | None = None,
        sort_by: str = "default",
        sort_order: Literal["asc", "desc"] | str = "desc",
        sort_title_name: str | None = None,
        origin_lng: float | None = None,
        origin_lat: float | None = None,
        origin_coord_system: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Filter and paginate shop list with deterministic order."""
        matched: list[_ShopSearchIndex] = []
        terms = _keyword_terms(keyword)
        shop_name_terms = _keyword_terms(shop_name)
        country_code_norm = str(country_code).strip().upper() if country_code and str(country_code).strip() else ""
        title_name_norm = _normalize_title_name(title_name)
        province_name_norm = _normalize_region_name(province_name)
        city_name_norm = _normalize_region_name(city_name)
        county_name_norm = _normalize_region_name(county_name)
        for entry in self._search_index:
            if country_code_norm and entry.country_code_norm != country_code_norm:
                continue
            if province_code and entry.province_code != province_code:
                continue
            if city_code and entry.city_code != city_code:
                continue
            if county_code and entry.county_code != county_code:
                continue
            if province_name_norm and province_name_norm != entry.province_name_norm:
                continue
            if city_name_norm and city_name_norm != entry.city_name_norm:
                continue
            if county_name_norm and county_name_norm != entry.county_name_norm:
                continue
            if has_arcades is True and entry.arcade_count <= 0:
                continue
            if has_arcades is False and entry.arcade_count > 0:
                continue
            if terms and not all(term in entry.search_blob for term in terms):
                continue
            if shop_name_terms and not all(term in entry.shop_name_blob for term in shop_name_terms):
                continue
            if title_name_norm and title_name_norm not in entry.title_quantities:
                continue
            matched.append(entry)

        total = len(matched)
        start = max(0, (page - 1) * page_size)
        end = start + page_size
        if not matched or start >= total or end <= start:
            return [], total

        return self._paginate_sorted(
            matched,
            start=start,
            end=end,
            sort_by=sort_by,
            sort_order=sort_order,
            sort_title_name=sort_title_name,
            origin_lng=_as_float(origin_lng),
            origin_lat=_as_float(origin_lat),
            origin_coord_system=origin_coord_system,
        ), total

    @staticmethod
    def _paginate_sorted(
        matched: list[_ShopSearchIndex],
        *,
        start: int,
        end: int,
        sort_by: str,
        sort_order: Literal["asc", "desc"] | str,
        sort_title_name: str | None,
        origin_lng: float | None,
        origin_lat: float | None,
        origin_coord_system: str | None,
    ) -> list[dict[str, Any]]:
        normalized_by = (sort_by or "default").strip().lower()
        if normalized_by == "source_id":
            normalized_by = "id"
        if normalized_by not in _SORT_BY_VALUES:
            normalized_by = "default"

        normalized_order = (sort_order or "desc").strip().lower()
        if normalized_order not in _SORT_ORDER_VALUES:
            normalized_order = "desc"
        reverse = normalized_order == "desc"

        if normalized_by == "distance" and _valid_lng_lat(origin_lng, origin_lat):
            assert origin_lng is not None and origin_lat is not None
            return LocalArcadeStore._paginate_by_distance(
                matched,
                start=start,
                end=end,
                reverse=reverse,
                origin_lng=origin_lng,
                origin_lat=origin_lat,
                origin_coord_system=origin_coord_system,
            )

        if normalized_by == "default" or (normalized_by == "distance" and not _valid_lng_lat(origin_lng, origin_lat)):
            return [entry.row for entry in matched[start:end]]

        key_fn = None
        if normalized_by == "title_quantity":
            title_name_norm = _normalize_title_name(sort_title_name)
            if not title_name_norm:
                return [entry.row for entry in matched[start:end]]
            key_fn = lambda e: (e.title_quantities.get(title_name_norm, 0), e.updated_at, e.shop_id)
        elif normalized_by == "arcade_count":
            key_fn = lambda e: (e.arcade_count, e.updated_at, e.shop_id)
        elif normalized_by == "updated_at":
            key_fn = lambda e: (e.updated_at, e.shop_id)
        else:
            key_fn = lambda e: e.shop_id

        if end <= 200 and end * 4 < len(matched):
            top = heapq.nlargest(end, matched, key=key_fn) if reverse else heapq.nsmallest(end, matched, key=key_fn)
            return [entry.row for entry in top[start:end]]

        ordered = sorted(matched, key=key_fn, reverse=reverse)
        return [entry.row for entry in ordered[start:end]]

    @staticmethod
    def _paginate_by_distance(
        matched: list[_ShopSearchIndex],
        *,
        start: int,
        end: int,
        reverse: bool,
        origin_lng: float,
        origin_lat: float,
        origin_coord_system: str | None,
    ) -> list[dict[str, Any]]:
        coord_system = (origin_coord_system or "wgs84").strip().lower()
        if coord_system not in _COORD_SYSTEM_VALUES:
            coord_system = "wgs84"
        use_gcj = coord_system == "gcj02"
        ox, oy, oz = _unit_xyz(origin_lng, origin_lat)

        # Dot product on unit sphere is strictly decreasing with distance;
        # sorting by -dot (asc) or +dot (desc) gives exact Haversine order.
        scored: list[tuple[float, int, _ShopSearchIndex, tuple[float, float]]] = []
        without_coords: list[_ShopSearchIndex] = []
        for entry in matched:
            xyz = entry.gcj02_xyz if use_gcj else entry.wgs84_xyz
            coords = entry.gcj02_coords if use_gcj else entry.wgs84_coords
            if xyz is None or coords is None:
                without_coords.append(entry)
                continue
            dot = ox * xyz[0] + oy * xyz[1] + oz * xyz[2]
            metric = dot if reverse else -dot
            scored.append((metric, entry.shop_id, entry, coords))

        page_rows: list[dict[str, Any]] = []
        if start < len(scored):
            scored_end = min(end, len(scored))
            if scored_end <= 200 and scored_end * 4 < len(scored):
                top = heapq.nsmallest(scored_end, scored, key=lambda item: (item[0], item[1]))
            else:
                top = sorted(scored, key=lambda item: (item[0], item[1]))
            for _, _, entry, coords in top[start:scored_end]:
                distance_m = _haversine_meters(origin_lng, origin_lat, coords[0], coords[1])
                payload = dict(entry.row)
                payload["distance_m"] = int(round(distance_m))
                page_rows.append(payload)

        if end > len(scored) and without_coords:
            missing_start = max(0, start - len(scored))
            missing_end = end - len(scored)
            without_coords.sort(key=lambda e: e.shop_id)
            for entry in without_coords[missing_start:missing_end]:
                page_rows.append(entry.row)

        return page_rows

    def get_shop(self, shop_id: int) -> dict[str, Any] | None:
        """Fetch one shop by its merged-catalog id."""
        return self._by_id.get(shop_id)

    def list_countries(self) -> list[dict[str, Any]]:
        """Return available country/region entries ordered by shop count."""
        return self._countries

    def list_provinces(self, country_code: str | None = None) -> list[dict[str, Any]]:
        """Return first-level region entries for a country (defaults to CN)."""
        target = _normalize_country_code(country_code)
        return self._provinces_by_country.get(target, [])

    def list_cities(
        self,
        province_code: str | None = None,
        *,
        country_code: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return city entries under one province code or across one country."""
        if province_code:
            return self._cities_by_province.get(province_code, [])
        if country_code:
            return self._cities_by_country.get(_normalize_country_code(country_code), [])
        return []

    def list_counties(self, city_code: str) -> list[dict[str, Any]]:
        """Return county entries under one city code."""
        return self._counties.get(city_code, [])
