#!/usr/bin/env python3
"""ETL layer: merge the BEMANICN catalog with the nearcade seed snapshot.

Inputs
1. BEMANICN shop rows (``data/raw/bemanicn/shops_detail.jsonl`` or a processed
   ``arcade_shops.jsonl``), one JSON object per line.
2. The nearcade seed snapshot (``data/seed/shops.json`` and ``regions.json`` of
   https://github.com/Naptie/nearcade), MongoDB extended JSON.

Outputs
1. ``--runtime-output``: JSONL rows compatible with ``LocalArcadeStore`` (one
   row per merged shop, full fields, for local runtime use only).
2. ``--dataset-dir``: the redacted open dataset (``arcades.jsonl`` +
   ``manifest.json``) published under MPL-2.0.
3. ``--report``: QA report with match/merge counts.

Identity rules (deterministic, no fuzzy matching)
- nearcade shops imported from BEMANICN keep ``nearcade_id = 10000 + bemanicn_id``
  and the original ``createdAt``. A pair is merged only when both hold; other
  rows stay single-source.
- Every row carries one integer ``id``. Rows that exist in BEMANICN keep its
  BEMANICN id, so existing links, sessions and evaluation fixtures stay valid.
  nearcade-only rows get ``10000000 + nearcade_id``, a stable block that cannot
  collide with BEMANICN ids. Upstream ids are used only while merging; output
  rows keep the primary ``source`` but no per-row source refs or links.
- Field precedence for merged rows: nearcade for catalog facts it maintains
  (name, address, coordinates, region, machines, opening hours, updated time);
  BEMANICN for fields nearcade does not carry (pinyin, transport, price, ...).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

BEMANICN = "bemanicn"
NEARCADE = "nearcade"
NEARCADE_ID_OFFSET = 10000
# nearcade-only rows are renumbered into a reserved block so the merged catalog
# has one integer identity without colliding with BEMANICN ids.
NEARCADE_ONLY_ID_BASE = 10_000_000
DATASET_SCHEMA_VERSION = 3

# Territories whose stored coordinates are GCJ-02 (mainland China and the SARs).
# Taiwan (CN-71) and everywhere else store WGS-84. Mirrors nearcade's rule.
_GCJ02_PROVINCES_EXCLUDED = ("CN-71",)

_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _ejson_date(value: Any) -> str | None:
    """Return an ISO-8601 UTC string from EJSON ``{"$date": ...}`` or a plain string."""
    if isinstance(value, dict):
        value = value.get("$date")
        if isinstance(value, dict):  # canonical EJSON: {"$date": {"$numberLong": "..."}}
            millis = _as_int(value.get("$numberLong"))
            if millis is None:
                return None
            return datetime.fromtimestamp(millis / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return _normalize_iso(value)


def _normalize_iso(value: Any) -> str | None:
    text = _text(value)
    if text is None:
        return None
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _same_second(left: Any, right: Any) -> bool:
    a = _normalize_iso(left)
    b = _normalize_iso(right)
    return a is not None and a == b


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON ({exc.msg})") from exc
            if not isinstance(payload, dict):
                raise ValueError(f"{path}:{line_no}: expected a JSON object")
            rows.append(payload)
    return rows


def read_json_array(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"{path}: expected a JSON array")
    return [item for item in payload if isinstance(item, dict)]


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    temp = path.with_name(f"{path.name}.tmp")
    with temp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")
            count += 1
    temp.replace(path)
    return count


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# regions
# ---------------------------------------------------------------------------


class RegionIndex:
    """Lookup over nearcade ``regions.json`` (id -> level / localized names)."""

    def __init__(self, regions: Iterable[dict[str, Any]]) -> None:
        self._by_id: dict[str, dict[str, Any]] = {}
        for region in regions:
            region_id = region.get("id")
            if isinstance(region_id, str) and region_id:
                self._by_id[region_id] = region

    def __contains__(self, region_id: object) -> bool:
        return isinstance(region_id, str) and region_id in self._by_id

    def level(self, region_id: str) -> str | None:
        region = self._by_id.get(region_id)
        level = region.get("level") if region else None
        return level if isinstance(level, str) else None

    def name(self, region_id: str, locale: str = "zh") -> str | None:
        region = self._by_id.get(region_id)
        names = region.get("name") if region else None
        if not isinstance(names, dict):
            return None
        return _text(names.get(locale)) or _text(names.get("en"))

    def path(self, chain: list[str]) -> list[dict[str, Any]]:
        return [
            {
                "id": region_id,
                "level": self.level(region_id),
                "name_zh": self.name(region_id, "zh"),
                "name_en": self.name(region_id, "en"),
            }
            for region_id in chain
        ]


def _adcode12(region_id: str) -> str | None:
    """Map ``CN-31`` / ``CN-4401`` / ``CN-440106`` / ``CN-441900119`` to 12-digit adcodes."""
    if not region_id.startswith("CN-"):
        return None
    digits = region_id[3:]
    if not digits.isdigit():
        return None
    if len(digits) in (2, 4, 6):
        return digits.ljust(12, "0")
    if len(digits) == 9:  # township / street level
        return digits.ljust(12, "0")
    return None


def _region_chain(shop: dict[str, Any]) -> list[str]:
    address = shop.get("address")
    chain = address.get("region") if isinstance(address, dict) else None
    if not isinstance(chain, list):
        return []
    result: list[str] = []
    for item in chain:
        if isinstance(item, str) and item:
            result.append(item)
        elif isinstance(item, dict) and isinstance(item.get("id"), str):
            result.append(item["id"])
    return result


def coordinate_system_for(chain: list[str], declared: Any = None) -> str:
    """Return ``gcj02`` or ``wgs84`` for a shop's stored coordinates."""
    if isinstance(declared, str) and declared.strip().upper() in {"GCJ02", "WGS84"}:
        return declared.strip().lower()
    if not chain:
        return "wgs84"
    if any(region_id.startswith(_GCJ02_PROVINCES_EXCLUDED) for region_id in chain):
        return "wgs84"
    return "gcj02" if chain[0] in {"CN", "HK", "MO"} else "wgs84"


@dataclass(frozen=True)
class AdminFields:
    country_code: str | None = None
    province_code: str | None = None
    province_name: str | None = None
    city_code: str | None = None
    city_name: str | None = None
    county_code: str | None = None
    county_name: str | None = None


def admin_fields(chain: list[str], regions: RegionIndex) -> AdminFields:
    """Project a region chain onto the province/city/county fields of the read model."""
    if not chain:
        return AdminFields()
    country = chain[0]
    rest = chain[1:]
    if country != "CN":
        names = [regions.name(region_id, "zh") for region_id in rest]
        return AdminFields(
            country_code=country,
            province_code=rest[0] if len(rest) >= 1 else None,
            province_name=names[0] if len(names) >= 1 else None,
            city_code=rest[1] if len(rest) >= 2 else None,
            city_name=names[1] if len(names) >= 2 else None,
            county_code=rest[2] if len(rest) >= 3 else None,
            county_name=names[2] if len(names) >= 3 else None,
        )

    province = next((item for item in rest if regions.level(item) == "province"), None)
    city = next((item for item in rest if regions.level(item) == "city"), None)
    county = next((item for item in rest if regions.level(item) in {"county", "street"}), None)
    province_name = regions.name(province, "zh") if province else None
    city_name = regions.name(city, "zh") if city else None
    city_code = _adcode12(city) if city else None
    province_code = _adcode12(province) if province else None
    if province_code and not city:
        # Municipalities (CN-11/12/31/50) have no city level in nearcade; the
        # read model files them under "<province>01", matching BEMANICN.
        city_code = province_code[:2] + "0100000000"
        city_name = province_name
    elif city_name == "省直辖县级行政区划" and county:
        # Province-administered county-level cities (e.g. 仙桃市) act as their
        # own city in the read model, matching BEMANICN.
        city_code = _adcode12(county)
        city_name = regions.name(county, "zh")
    return AdminFields(
        country_code="CN",
        province_code=province_code,
        province_name=province_name,
        city_code=city_code,
        city_name=city_name,
        county_code=_adcode12(county) if county else None,
        county_name=regions.name(county, "zh") if county else None,
    )


# ---------------------------------------------------------------------------
# opening hours
# ---------------------------------------------------------------------------


def _minutes(entry: Any) -> int | None:
    if not isinstance(entry, dict):
        return None
    hour = _as_int(entry.get("hour"))
    minute = _as_int(entry.get("minute")) or 0
    if hour is None or not 0 <= hour <= 47 or not 0 <= minute <= 59:
        return None
    return hour * 60 + minute


def canonical_opening_hours(raw: Any) -> list[dict[str, Any]] | None:
    """Return seven ``{day, open, close}`` rows (Monday first), or ``None``.

    nearcade stores one interval for the whole week or seven (Monday..Sunday).
    A close time at or before the open time runs into the next day; a close
    time of ``HH:MM`` beyond 24h is written as ``"+1 HH:MM"`` to stay readable.
    """
    if not isinstance(raw, list) or len(raw) not in (1, 7):
        return None
    intervals: list[tuple[int, int]] = []
    for item in raw:
        if not isinstance(item, list) or len(item) != 2:
            return None
        open_min = _minutes(item[0])
        close_min = _minutes(item[1])
        if open_min is None or close_min is None:
            return None
        open_min %= 1440
        if close_min <= open_min:
            close_min += 1440
        intervals.append((open_min, close_min))
    if len(intervals) == 1:
        intervals = intervals * 7
    return [
        {"day": day, "open": _format_minute(open_min), "close": _format_minute(close_min)}
        for day, (open_min, close_min) in zip(_WEEKDAYS, intervals)
    ]


def _format_minute(total: int) -> str:
    prefix = "+1 " if total >= 1440 else ""
    total %= 1440
    return f"{prefix}{total // 60:02d}:{total % 60:02d}"


def hours_projection(hours: list[dict[str, Any]] | None) -> tuple[float | None, float | None]:
    """Project uniform weekly hours onto legacy ``start_time``/``end_time`` hour numbers.

    Varying weekly schedules return ``(None, None)``: a single pair would lie.
    """
    if not hours:
        return None, None
    pairs = {(item["open"], item["close"]) for item in hours}
    if len(pairs) != 1:
        return None, None
    open_text, close_text = next(iter(pairs))
    return _hours_number(open_text), _hours_number(close_text)


def _hours_number(text: str) -> float:
    next_day = text.startswith("+1 ")
    clock = text[3:] if next_day else text
    hour, minute = (int(part) for part in clock.split(":"))
    value = hour + minute / 60 + (24 if next_day else 0)
    return int(value) if value.is_integer() else round(value, 4)


# ---------------------------------------------------------------------------
# normalization
# ---------------------------------------------------------------------------


def _machines_from_nearcade(games: Any) -> list[dict[str, Any]]:
    machines: list[dict[str, Any]] = []
    if not isinstance(games, list):
        return machines
    for game in games:
        if not isinstance(game, dict):
            continue
        machines.append(
            {
                "id": _as_int(game.get("gameId")),
                "title_id": _as_int(game.get("titleId")),
                "title_name": _text(game.get("name")),
                "quantity": _as_int(game.get("quantity")),
                "version": _text(game.get("version")),
                "coin": _text(game.get("cost")),
                "eacoin": None,
                "comment": _text(game.get("comment")),
            }
        )
    return machines


def _machines_from_bemanicn(arcades: Any) -> list[dict[str, Any]]:
    machines: list[dict[str, Any]] = []
    if not isinstance(arcades, list):
        return machines
    for item in arcades:
        if not isinstance(item, dict):
            continue
        machines.append(
            {
                "id": _as_int(item.get("id")),
                "title_id": _as_int(item.get("title_id")),
                "title_name": _text(item.get("title_name")),
                "quantity": _as_int(item.get("quantity")),
                "version": _text(item.get("version")),
                "coin": item.get("coin"),
                "eacoin": item.get("eacoin"),
                "comment": _text(item.get("comment")),
            }
        )
    return machines


def _coordinates(shop: dict[str, Any]) -> tuple[float, float] | None:
    location = shop.get("location")
    coords = location.get("coordinates") if isinstance(location, dict) else None
    if not isinstance(coords, list) or len(coords) != 2:
        return None
    lng = _as_float(coords[0])
    lat = _as_float(coords[1])
    if lng is None or lat is None or not (-180 <= lng <= 180 and -90 <= lat <= 90):
        return None
    return lng, lat


@dataclass
class MergeStats:
    bemanicn_rows: int = 0
    nearcade_rows: int = 0
    merged: int = 0
    bemanicn_only: int = 0
    nearcade_only: int = 0
    id_offset_candidates: int = 0
    id_offset_rejected_created_at: int = 0
    skipped: Counter = field(default_factory=Counter)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bemanicn_rows": self.bemanicn_rows,
            "nearcade_rows": self.nearcade_rows,
            "merged": self.merged,
            "bemanicn_only": self.bemanicn_only,
            "nearcade_only": self.nearcade_only,
            "total": self.merged + self.bemanicn_only + self.nearcade_only,
            "id_offset_candidates": self.id_offset_candidates,
            "id_offset_rejected_created_at": self.id_offset_rejected_created_at,
            "skipped": dict(self.skipped),
        }


def _bemanicn_created(row: dict[str, Any]) -> Any:
    return row.get("created_at") if row.get("created_at") is not None else row.get("created_at_src")


def _bemanicn_updated(row: dict[str, Any]) -> Any:
    return row.get("updated_at") if row.get("updated_at") is not None else row.get("updated_at_src")


def nearcade_fields(shop: dict[str, Any], regions: RegionIndex) -> dict[str, Any]:
    """Normalize one nearcade seed shop into read-model fields (no identity yet)."""
    chain = _region_chain(shop)
    admin = admin_fields(chain, regions)
    coords = _coordinates(shop)
    location = shop.get("location") if isinstance(shop.get("location"), dict) else {}
    coord_system = coordinate_system_for(chain, location.get("coordinateSystem"))
    hours = canonical_opening_hours(shop.get("openingHours"))
    start_time, end_time = hours_projection(hours)
    address = shop.get("address") if isinstance(shop.get("address"), dict) else {}
    lng_gcj = lat_gcj = lng_wgs = lat_wgs = None
    if coords is not None:
        if coord_system == "gcj02":
            lng_gcj, lat_gcj = coords
        else:
            # GCJ-02 equals WGS-84 outside mainland China; mirror it so maps
            # that only read gcj02 still place the shop.
            lng_wgs, lat_wgs = coords
            lng_gcj, lat_gcj = coords
    machines = _machines_from_nearcade(shop.get("games"))
    return {
        "name": _text(shop.get("name")),
        "address": _text(address.get("detailed")),
        "country_code": admin.country_code,
        "province_code": admin.province_code,
        "province_name": admin.province_name,
        "city_code": admin.city_code,
        "city_name": admin.city_name,
        "county_code": admin.county_code,
        "county_name": admin.county_name,
        "region_path": regions.path(chain) if chain else [],
        "longitude_gcj02": lng_gcj,
        "latitude_gcj02": lat_gcj,
        "longitude_wgs84": lng_wgs,
        "latitude_wgs84": lat_wgs,
        "coord_system": coord_system if coords is not None else None,
        "opening_hours": hours,
        "start_time": start_time,
        "end_time": end_time,
        "created_at": _ejson_date(shop.get("createdAt")),
        "updated_at": _ejson_date(shop.get("updatedAt")),
        "arcades": machines,
    }


_ADMIN_KEYS = (
    "province_code",
    "province_name",
    "city_code",
    "city_name",
    "county_code",
    "county_name",
)
_ADMIN_LEVELS = (
    ("province_code", "province_name"),
    ("city_code", "city_name"),
    ("county_code", "county_name"),
)


def _canonical_admin_names(rows: Iterable[dict[str, Any]]) -> dict[str, str]:
    """Code -> name already used by the read model, so one code keeps one name."""
    names: dict[str, str] = {}
    for row in rows:
        for code_key, name_key in _ADMIN_LEVELS:
            code = _text(row.get(code_key))
            name = _text(row.get(name_key))
            if code and name:
                names.setdefault(code, name)
    return names


def _apply_canonical_names(row: dict[str, Any], names: dict[str, str]) -> None:
    for code_key, name_key in _ADMIN_LEVELS:
        code = row.get(code_key)
        if isinstance(code, str) and code in names:
            row[name_key] = names[code]


def build_runtime_rows(
    bemanicn_rows: list[dict[str, Any]],
    nearcade_shops: list[dict[str, Any]],
    regions: RegionIndex,
) -> tuple[list[dict[str, Any]], MergeStats]:
    """Merge both sources into LocalArcadeStore-compatible rows."""
    stats = MergeStats(bemanicn_rows=len(bemanicn_rows), nearcade_rows=len(nearcade_shops))

    nearcade_by_id: dict[int, dict[str, Any]] = {}
    for shop in nearcade_shops:
        shop_id = _as_int(shop.get("id"))
        if shop_id is None or not _text(shop.get("name")):
            stats.skipped["nearcade_invalid"] += 1
            continue
        if shop_id in nearcade_by_id:
            stats.skipped["nearcade_duplicate_id"] += 1
            continue
        nearcade_by_id[shop_id] = shop

    rows: list[dict[str, Any]] = []
    claimed_nearcade: set[int] = set()
    seen_bemanicn: set[int] = set()
    used_ids: set[int] = set()

    def claim(shop_id: int) -> int:
        if shop_id in used_ids:
            raise ValueError(f"duplicate merged shop id: {shop_id}")
        used_ids.add(shop_id)
        return shop_id

    for bem in bemanicn_rows:
        bem_id = _as_int(bem.get("source_id"))
        if bem_id is None or not _text(bem.get("name")):
            stats.skipped["bemanicn_invalid"] += 1
            continue
        if bem_id in seen_bemanicn:
            stats.skipped["bemanicn_duplicate_id"] += 1
            continue
        seen_bemanicn.add(bem_id)
        claim(bem_id)

        candidate_id = bem_id + NEARCADE_ID_OFFSET
        candidate = nearcade_by_id.get(candidate_id)
        pair = None
        if candidate is not None:
            stats.id_offset_candidates += 1
            if _same_second(_bemanicn_created(bem), _ejson_date(candidate.get("createdAt"))):
                pair = candidate
            else:
                stats.id_offset_rejected_created_at += 1

        row = _bemanicn_base(bem, bem_id)
        if pair is None:
            stats.bemanicn_only += 1
            rows.append(row)
            continue

        claimed_nearcade.add(candidate_id)
        stats.merged += 1
        overlay = nearcade_fields(pair, regions)
        keep_bemanicn_admin = bool(row.get("province_code"))
        for key, value in overlay.items():
            if key == "created_at":
                continue
            if keep_bemanicn_admin and key in _ADMIN_KEYS:
                # Same province in every verified pair; BEMANICN's adcodes and
                # names already back the region filters, so keep them stable.
                continue
            if value in (None, "", []) and row.get(key) not in (None, "", []):
                continue  # nearcade has nothing better; keep BEMANICN's value
            row[key] = value
        # Uniform BEMANICN hours remain only when nearcade has none.
        if overlay["opening_hours"] is not None:
            row["start_time"], row["end_time"] = overlay["start_time"], overlay["end_time"]
        row["arcade_count"] = len(row.get("arcades") or [])
        rows.append(row)

    canonical_names = _canonical_admin_names(rows)
    for shop_id, shop in sorted(nearcade_by_id.items()):
        if shop_id in claimed_nearcade:
            continue
        stats.nearcade_only += 1
        fields = nearcade_fields(shop, regions)
        if fields.get("country_code") == "CN":
            _apply_canonical_names(fields, canonical_names)
        row = {
            "id": claim(NEARCADE_ONLY_ID_BASE + shop_id),
            "source": NEARCADE,
            "name_pinyin": None,
            "transport": None,
            "url": None,
            "comment": None,
            "status": None,
            "type": None,
            "pay_type": None,
            "locked": None,
            "ea_status": None,
            "price": None,
            "fav_count": None,
            "collab": None,
            "image_thumb": None,
            "events": [],
            **fields,
        }
        row["arcade_count"] = len(row.get("arcades") or [])
        rows.append(row)

    rows.sort(key=lambda item: item["id"])
    return rows, stats


def _bemanicn_base(bem: dict[str, Any], bem_id: int) -> dict[str, Any]:
    machines = _machines_from_bemanicn(bem.get("arcades"))
    return {
        "id": bem_id,
        "source": BEMANICN,
        "name": _text(bem.get("name")),
        "name_pinyin": _text(bem.get("name_pinyin")),
        "address": _text(bem.get("address")),
        "transport": _text(bem.get("transport")),
        "url": _text(bem.get("url")),
        "comment": bem.get("comment") if isinstance(bem.get("comment"), str) else None,
        "country_code": "CN",
        "province_code": _text(bem.get("province_code")),
        "province_name": _text(bem.get("province_name")),
        "city_code": _text(bem.get("city_code")),
        "city_name": _text(bem.get("city_name")),
        "county_code": _text(bem.get("county_code")),
        "county_name": _text(bem.get("county_name")),
        "region_path": [],
        "longitude_gcj02": _as_float(bem.get("longitude_gcj02")),
        "latitude_gcj02": _as_float(bem.get("latitude_gcj02")),
        "longitude_wgs84": _as_float(bem.get("longitude_wgs84")),
        "latitude_wgs84": _as_float(bem.get("latitude_wgs84")),
        "coord_system": "gcj02" if _as_float(bem.get("longitude_gcj02")) is not None else None,
        "status": bem.get("status"),
        "type": bem.get("type"),
        "pay_type": bem.get("pay_type"),
        "locked": bem.get("locked"),
        "ea_status": bem.get("ea_status"),
        "price": bem.get("price"),
        "opening_hours": None,
        "start_time": bem.get("start_time"),
        "end_time": bem.get("end_time"),
        "fav_count": _as_int(bem.get("fav_count")),
        "created_at": _normalize_iso(_bemanicn_created(bem)),
        "updated_at": _normalize_iso(_bemanicn_updated(bem)),
        "collab": bem.get("collab") if isinstance(bem.get("collab"), bool) else None,
        "image_thumb": bem.get("image_thumb") if isinstance(bem.get("image_thumb"), dict) else None,
        "events": bem.get("events") if isinstance(bem.get("events"), list) else [],
        "arcades": machines,
        "arcade_count": len(machines),
    }


# ---------------------------------------------------------------------------
# open dataset (redacted)
# ---------------------------------------------------------------------------

# Whitelist of fields published in the open dataset. Everything else (shop-level
# comment, raw payloads, images, internal flags, favorites, owner ids) is dropped.
_DATASET_SHOP_FIELDS = (
    "id",
    "source",
    "name",
    "name_pinyin",
    "address",
    "transport",
    "country_code",
    "province_code",
    "province_name",
    "city_code",
    "city_name",
    "county_code",
    "county_name",
    "region_path",
    "coord_system",
    "longitude",
    "latitude",
    "opening_hours",
    "start_time",
    "end_time",
    "price",
    "created_at",
    "updated_at",
    "arcades",
)
_DATASET_MACHINE_FIELDS = ("title_id", "title_name", "quantity", "version", "coin", "comment")


def dataset_row(row: dict[str, Any]) -> dict[str, Any]:
    """Project a runtime row onto the published, redacted dataset schema."""
    coord_system = row.get("coord_system")
    if coord_system == "wgs84":
        longitude, latitude = row.get("longitude_wgs84"), row.get("latitude_wgs84")
    elif coord_system == "gcj02":
        longitude, latitude = row.get("longitude_gcj02"), row.get("latitude_gcj02")
    else:
        longitude = latitude = None
    projected = {
        **row,
        "longitude": longitude,
        "latitude": latitude,
        "coord_system": coord_system if longitude is not None else None,
        "arcades": [
            {key: machine.get(key) for key in _DATASET_MACHINE_FIELDS}
            for machine in row.get("arcades") or []
            if isinstance(machine, dict)
        ],
    }
    return {key: projected.get(key) for key in _DATASET_SHOP_FIELDS}


@dataclass(frozen=True)
class SeedProvenance:
    repository: str
    commit: str
    snapshot_at: str | None


def build_manifest(
    *,
    rows: list[dict[str, Any]],
    stats: MergeStats,
    provenance: SeedProvenance,
    bemanicn_snapshot_at: str | None,
    data_file: Path,
) -> dict[str, Any]:
    countries = Counter(row.get("country_code") or "unknown" for row in rows)
    return {
        "name": "arcadegent-merged-arcades",
        "schema_version": DATASET_SCHEMA_VERSION,
        "license": "MPL-2.0",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "id_scheme": {
            "bemanicn": "native BEMANICN source_id",
            "nearcade_only": f"{NEARCADE_ONLY_ID_BASE} + nearcade_id",
        },
        "files": {
            data_file.name: {
                "rows": len(rows),
                "sha256": sha256_file(data_file),
            }
        },
        "counts": {
            **stats.to_dict(),
            "countries": dict(sorted(countries.items(), key=lambda item: (-item[1], item[0]))),
        },
        "sources": [
            {
                "name": "nearcade",
                "url": "https://nearcade.cn",
                "repository": provenance.repository,
                "seed_commit": provenance.commit,
                "snapshot_at": provenance.snapshot_at,
                "license": "MPL-2.0",
            },
            {
                "name": "BEMANICN 全国音游地图",
                "url": "https://map.bemanicn.com",
                "snapshot_at": bemanicn_snapshot_at,
            },
            {
                "name": "Zenius -I- vanisher.com",
                "url": "https://zenius-i-vanisher.com/v5.2/arcades.php",
                "note": "Upstream of nearcade's overseas shops; included via the nearcade seed.",
            },
        ],
        "redaction": {
            "dropped_fields": [
                "shop-level comment",
                "raw source payloads",
                "image references",
                "owner and claim flags",
                "favorite counts and internal status flags",
            ],
            "kept_fields": "machine-level comment, as in the nearcade seed",
        },
    }


def _max_iso(values: Iterable[Any]) -> str | None:
    normalized = [value for value in (_normalize_iso(item) for item in values) if value]
    return max(normalized) if normalized else None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build Arcadegent JSONL from the public nearcade GitHub seed snapshot (optionally merging a local compatible catalog)."
    )
    parser.add_argument(
        "--bemanicn",
        type=Path,
        default=None,
        help="Optional local BEMANICN-compatible shops JSONL to merge with the nearcade seed.",
    )
    parser.add_argument("--nearcade-shops", type=Path, required=True, help="nearcade data/seed/shops.json.")
    parser.add_argument("--nearcade-regions", type=Path, required=True, help="nearcade data/seed/regions.json.")
    parser.add_argument("--seed-commit", required=True, help="nearcade commit the seed files were read from.")
    parser.add_argument(
        "--seed-repository",
        default="https://github.com/Naptie/nearcade",
        help="nearcade repository URL recorded in the manifest.",
    )
    parser.add_argument("--runtime-output", type=Path, help="Full JSONL for LocalArcadeStore (private).")
    parser.add_argument("--dataset-dir", type=Path, help="Directory for the redacted open dataset.")
    parser.add_argument("--report", type=Path, help="QA report JSON path.")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[0-9a-f]{7,40}", args.seed_commit):
        parser.error("--seed-commit must be a git commit hash")
    if args.runtime_output is None and args.dataset_dir is None:
        parser.error("set --runtime-output and/or --dataset-dir")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    bemanicn_rows = read_jsonl(args.bemanicn) if args.bemanicn is not None else []
    nearcade_shops = read_json_array(args.nearcade_shops)
    regions = RegionIndex(read_json_array(args.nearcade_regions))

    rows, stats = build_runtime_rows(bemanicn_rows, nearcade_shops, regions)
    unresolved_regions = sum(
        1
        for shop in nearcade_shops
        for region_id in _region_chain(shop)
        if region_id not in regions
    )

    if args.runtime_output is not None:
        write_jsonl(args.runtime_output, rows)

    if args.dataset_dir is not None:
        data_file = args.dataset_dir / "arcades.jsonl"
        published = [dataset_row(row) for row in rows]
        write_jsonl(data_file, published)
        provenance = SeedProvenance(
            repository=args.seed_repository,
            commit=args.seed_commit,
            snapshot_at=_max_iso(_ejson_date(shop.get("updatedAt")) for shop in nearcade_shops),
        )
        manifest = build_manifest(
            rows=published,
            stats=stats,
            provenance=provenance,
            bemanicn_snapshot_at=_max_iso(_bemanicn_updated(row) for row in bemanicn_rows),
            data_file=data_file,
        )
        write_json(args.dataset_dir / "manifest.json", manifest)

    report = {**stats.to_dict(), "unresolved_region_ids": unresolved_regions}
    if args.report is not None:
        write_json(args.report, report)
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
