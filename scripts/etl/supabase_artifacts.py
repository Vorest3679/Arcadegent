"""Pure payload builders and artifact readers for Supabase sync."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MERGED_ID_BASE = 10_000_000

SHOP_TEXT_COLUMNS = {
    "status",
    "type",
    "pay_type",
    "locked",
    "ea_status",
    "price",
    "start_time",
    "end_time",
}
SHOP_COLUMNS = (
    "catalog_id",
    "source",
    "source_id",
    "source_url",
    "name",
    "name_pinyin",
    "address",
    "transport",
    "url",
    "comment",
    "province_code",
    "province_name",
    "city_code",
    "city_name",
    "county_code",
    "county_name",
    "longitude_gcj02",
    "latitude_gcj02",
    "longitude_wgs84",
    "latitude_wgs84",
    "status",
    "type",
    "pay_type",
    "locked",
    "ea_status",
    "price",
    "start_time",
    "end_time",
    "fav_count",
    "created_at_src",
    "updated_at_src",
    "option1",
    "option2",
    "option3",
    "option4",
    "option5",
    "collab",
    "image_thumb",
    "events",
    "raw",
    "ingest_batch_id",
    "country_code",
    "opening_hours",
    "region_path",
    "coord_system",
)
TITLE_TEXT_COLUMNS = {"title_id", "coin", "eacoin"}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            raw = line.strip()
            if not raw:
                continue
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError(f"jsonl_row_must_be_object:{path}:{line_no}")
            rows.append(payload)
    return rows


def load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"json_must_be_object:{path}")
    return payload


def coerce_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def merged_catalog_id(row: dict[str, Any]) -> int | None:
    value = row.get("catalog_id", row.get("id", row.get("source_id")))
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def merged_source_id(row: dict[str, Any]) -> int | None:
    """Recover the upstream id used by ``arcade_titles`` from the merged row."""
    explicit = row.get("source_id")
    if isinstance(explicit, int) and not isinstance(explicit, bool):
        return explicit
    catalog_id = merged_catalog_id(row)
    if catalog_id is None:
        return None
    source = row.get("source")
    if source == "bemanicn":
        return catalog_id
    if source == "nearcade" and catalog_id >= MERGED_ID_BASE:
        return catalog_id - MERGED_ID_BASE
    return None


def build_shop_payload(row: dict[str, Any], *, batch_id: str | None = None) -> dict[str, Any]:
    from scripts.etl.supabase_geo import extract_shop_coordinates

    catalog_id = merged_catalog_id(row)
    source_id = merged_source_id(row)
    if catalog_id is None or source_id is None:
        raise ValueError(f"shop row is missing a usable id: {row.get('name')!r}")
    coords = extract_shop_coordinates(row)
    payload = {
        "catalog_id": catalog_id,
        "source": row.get("source"),
        "source_id": source_id,
        "source_url": row.get("source_url"),
        "name": row.get("name"),
        "name_pinyin": row.get("name_pinyin"),
        "address": row.get("address"),
        "transport": row.get("transport"),
        "url": row.get("url"),
        "comment": row.get("comment"),
        "province_code": row.get("province_code"),
        "province_name": row.get("province_name"),
        "city_code": row.get("city_code"),
        "city_name": row.get("city_name"),
        "county_code": row.get("county_code"),
        "county_name": row.get("county_name"),
        "longitude_gcj02": coords["longitude_gcj02"],
        "latitude_gcj02": coords["latitude_gcj02"],
        "longitude_wgs84": coords["longitude_wgs84"],
        "latitude_wgs84": coords["latitude_wgs84"],
        "status": row.get("status"),
        "type": row.get("type"),
        "pay_type": row.get("pay_type"),
        "locked": row.get("locked"),
        "ea_status": row.get("ea_status"),
        "price": row.get("price"),
        "start_time": row.get("start_time"),
        "end_time": row.get("end_time"),
        "fav_count": row.get("fav_count"),
        "created_at_src": row.get("created_at_src", row.get("created_at")),
        "updated_at_src": row.get("updated_at_src", row.get("updated_at")),
        "option1": row.get("option1"),
        "option2": row.get("option2"),
        "option3": row.get("option3"),
        "option4": row.get("option4"),
        "option5": row.get("option5"),
        "collab": row.get("collab"),
        "image_thumb": row.get("image_thumb"),
        "events": row.get("events") if isinstance(row.get("events"), list) else [],
        "raw": row.get("raw") if isinstance(row.get("raw"), dict) else {},
        "ingest_batch_id": batch_id or row.get("ingest_batch_id") or "unknown",
        "country_code": row.get("country_code"),
        "opening_hours": row.get("opening_hours"),
        "region_path": row.get("region_path") if isinstance(row.get("region_path"), list) else [],
        "coord_system": row.get("coord_system"),
    }
    for key in SHOP_TEXT_COLUMNS:
        payload[key] = coerce_text(payload.get(key))
    return {key: payload.get(key) for key in SHOP_COLUMNS}


def build_title_payload(row: dict[str, Any], *, batch_id: str | None = None) -> dict[str, Any]:
    payload = dict(row)
    payload.pop("id", None)
    for key in TITLE_TEXT_COLUMNS:
        payload[key] = coerce_text(payload.get(key))
    if batch_id is not None:
        payload["ingest_batch_id"] = batch_id
    return payload


def build_titles_from_shop_row(row: dict[str, Any], *, batch_id: str) -> list[dict[str, Any]]:
    source = row.get("source")
    source_id = merged_source_id(row)
    if source is None or source_id is None:
        return []
    titles: list[dict[str, Any]] = []
    for machine in row.get("arcades") or []:
        if not isinstance(machine, dict):
            continue
        titles.append(
            build_title_payload(
                {
                    "source": source,
                    "source_id": source_id,
                    "arcade_item_id": machine.get("id"),
                    "title_id": machine.get("title_id"),
                    "title_name": machine.get("title_name"),
                    "quantity": machine.get("quantity"),
                    "version": machine.get("version"),
                    "coin": machine.get("coin"),
                    "eacoin": machine.get("eacoin"),
                    "comment": machine.get("comment"),
                    "raw": machine,
                    "ingest_batch_id": batch_id,
                },
                batch_id=batch_id,
            )
        )
    return titles


def build_merged_ingest_run(
    *,
    batch_id: str,
    shops: int,
    titles: int,
    shops_path: Path,
    shop_ids: tuple[int, ...],
    limit: int | None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "batch_id": batch_id,
        "source": "merged",
        "started_at": now,
        "finished_at": now,
        "args": {
            "merged": True,
            "shops_path": str(shops_path),
            "shop_ids": list(shop_ids),
            "limit": limit,
        },
        "counts": {"shops": shops, "titles": titles},
        "failed_shop_ids": [],
        "outputs": {"shops_path": str(shops_path)},
        "created_at": now,
    }


def build_ingest_run_payload(row: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "batch_id",
        "source",
        "started_at",
        "finished_at",
        "args",
        "counts",
        "failed_shop_ids",
        "outputs",
        "created_at",
    }
    return {key: row.get(key) for key in allowed}
