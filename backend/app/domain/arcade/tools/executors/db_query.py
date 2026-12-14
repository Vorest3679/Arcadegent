"""Executor for the arcade search tool (``db_query_tool``)."""

from __future__ import annotations

import re
from typing import Any

from app.agent.artifacts.model import Artifact
from app.agent.tools.base import ToolOutcome
from app.agent.tools.spec import ToolContext
from app.domain.arcade.tools.executor_utils import as_region_code_or_name
from app.domain.arcade.tools.geo_outlier_filter import filter_geo_outliers, row_coordinates
from app.infra.db.identity import shop_id_of
from app.infra.observability.logger import get_logger

logger = get_logger(__name__)


def _memory_artifact(memory: dict[str, Any], key: str) -> Any:
    artifacts = memory.get("artifacts")
    if isinstance(artifacts, dict) and key in artifacts:
        return artifacts.get(key)
    return memory.get(key)


def _is_nearby_search_request(memory: dict[str, Any]) -> bool:
    last_request = memory.get("last_request")
    if not isinstance(last_request, dict):
        return False
    if last_request.get("intent") == "search_nearby":
        return True
    message = str(last_request.get("message") or "").lower()
    return bool(re.search(r"附近|最近|nearby|nearest|near me|near ", message))


def _with_shop_id(row: Any) -> Any:
    """Ensure a shop row carries the merged catalog ``id``."""
    if not isinstance(row, dict) or row.get("id") is not None:
        return row
    shop_id = shop_id_of(row)
    return {**row, "id": shop_id} if shop_id is not None else row


def _coerce_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_location_string(value: Any) -> tuple[float, float] | None:
    if not isinstance(value, str):
        return None
    parts = [part.strip() for part in value.split(",")]
    if len(parts) != 2:
        return None
    lng = _coerce_float(parts[0])
    lat = _coerce_float(parts[1])
    if lng is None or lat is None:
        return None
    return lng, lat


def _resolved_location_origin(memory: dict[str, Any]) -> dict[str, Any] | None:
    locations = _memory_artifact(memory, "resolved_locations")
    if not isinstance(locations, list):
        return None

    for item in locations:
        if not isinstance(item, dict):
            continue
        lng = _coerce_float(
            item.get("lng", item.get("lon", item.get("longitude")))
        )
        lat = _coerce_float(item.get("lat", item.get("latitude")))
        if lng is None or lat is None:
            parsed = _parse_location_string(item.get("location"))
            if parsed is None:
                continue
            lng, lat = parsed
        if not (-180 <= lng <= 180 and -90 <= lat <= 90):
            continue
        coord_system = str(
            item.get("coord_system")
            or item.get("coordinate_system")
            or item.get("coordsys")
            or "gcj02"
        ).strip().lower()
        if coord_system not in {"wgs84", "gcj02"}:
            coord_system = "gcj02"
        return {"lng": lng, "lat": lat, "coord_system": coord_system}
    return None


def prepare_arguments(raw_arguments: dict[str, Any], runtime_context: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    args = dict(raw_arguments)
    hydrated: list[str] = []
    location = _memory_artifact(runtime_context, "client_location")
    resolved_origin = _resolved_location_origin(runtime_context)
    has_client_location = isinstance(location, dict)
    if not has_client_location and resolved_origin is None:
        return args, hydrated

    current_sort = args.get("sort_by")
    normalized_sort = str(current_sort or "").strip().lower()
    if _is_nearby_search_request(runtime_context) and normalized_sort in {"", "default"}:
        args["sort_by"] = "distance"
        normalized_sort = "distance"
        hydrated.append("sort_by")

    if normalized_sort != "distance":
        return args, hydrated

    if args.get("sort_order") is None:
        args["sort_order"] = "asc"
        hydrated.append("sort_order")

    origin_source = location if has_client_location else resolved_origin
    origin_coord_system = "wgs84" if has_client_location else (resolved_origin or {}).get("coord_system")
    if args.get("origin_lng") is None and isinstance(origin_source, dict) and origin_source.get("lng") is not None:
        args["origin_lng"] = origin_source.get("lng")
        hydrated.append("origin_lng")
    if args.get("origin_lat") is None and isinstance(origin_source, dict) and origin_source.get("lat") is not None:
        args["origin_lat"] = origin_source.get("lat")
        hydrated.append("origin_lat")
    if args.get("origin_coord_system") is None:
        args["origin_coord_system"] = origin_coord_system or "gcj02"
        hydrated.append("origin_coord_system")
    return args, hydrated


def _apply_geo_outlier_filter(
    rows: list[dict[str, Any]],
    origin_lng: Any,
    origin_lat: Any,
) -> tuple[list[dict[str, Any]], list[tuple[dict[str, Any], float]]]:
    """Remove shops implausibly far from the query's geographic context.

    With a valid origin (hydrated for nearby/distance queries) rows are
    filtered by distance to that origin; otherwise the result set's own
    median center is used, so foreign-province artifacts are dropped even
    when the client location is unknown.
    """
    if not rows:
        return rows, []

    lng = _coerce_float(origin_lng)
    lat = _coerce_float(origin_lat)
    origin = None
    if lng is not None and lat is not None and -180 <= lng <= 180 and -90 <= lat <= 90:
        origin = (lng, lat)

    if origin is not None:
        kept, removed = filter_geo_outliers(rows, origin=origin)
        removed_ids = {id(row) for row, _ in removed}
        located_count = sum(1 for row in rows if row_coordinates(row) is not None)
        if located_count and len(removed_ids) == located_count:
            # Every located row is far from the origin — the origin is
            # likely unrelated to this query (e.g. user asking about
            # another city). Fall back to cluster mode instead of
            # returning an empty result.
            return filter_geo_outliers(rows)
        return kept, removed

    return filter_geo_outliers(rows)


# The compact default projection: region codes/names, coordinates, pricing and
# a title-name/quantity machine list. Heavy text and arrays (opening hours,
# transport, comments, machine version/coin details) are opt-in through
# ``include_fields`` so a full page of shops stays below the context renderer's
# per-tool-message budget. Full raw rows stay in ``Artifact`` storage.
_MODEL_SHOP_FIELDS = (
    "id",
    "source",
    "name",
    "country_code",
    "province_code",
    "province_name",
    "city_code",
    "city_name",
    "county_code",
    "county_name",
    "address",
    "longitude_gcj02",
    "latitude_gcj02",
    "longitude_wgs84",
    "latitude_wgs84",
    "distance_m",
    "arcade_count",
    "price",
)
_MODEL_ARCADE_FIELDS = ("title_name", "quantity")
_MODEL_ARCADE_DETAIL_FIELDS = ("title_name", "quantity", "version", "coin", "eacoin")

_INCLUDE_FIELD_VALUES = ("hours", "arcades_detail", "comment", "transport")
_INCLUDE_FIELD_SET = frozenset(_INCLUDE_FIELD_VALUES)

_WEEKDAY_LABELS = {
    "mon": "周一",
    "tue": "周二",
    "wed": "周三",
    "thu": "周四",
    "fri": "周五",
    "sat": "周六",
    "sun": "周日",
}


def _clip_text(value: Any, *, limit: int | None) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if limit is not None and len(text) > limit:
        return f"{text[:limit].rstrip()}…"
    return text


def _resolve_include_fields(
    value: Any,
    *,
    unrestricted: bool = False,
) -> tuple[frozenset[str], bool]:
    """Normalize ``include_fields`` into requested sections and a full-detail flag."""
    if unrestricted:
        return _INCLUDE_FIELD_SET, True
    if not isinstance(value, (list, tuple, set)):
        return frozenset(), False
    requested = {str(item).strip().lower() for item in value if isinstance(item, str)}
    if "all" in requested:
        return _INCLUDE_FIELD_SET, True
    return frozenset(item for item in requested if item in _INCLUDE_FIELD_SET), False


def _weekly_hours_text(value: Any) -> str | None:
    """Compress a canonical ``opening_hours`` array into grouped day ranges."""
    if not isinstance(value, list) or not value:
        return None
    groups: list[tuple[list[str], str]] = []
    for item in value:
        if not isinstance(item, dict):
            return None
        day = _WEEKDAY_LABELS.get(str(item.get("day")))
        open_text = _clip_text(item.get("open"), limit=None)
        close_text = _clip_text(item.get("close"), limit=None)
        if day is None or open_text is None or close_text is None:
            return None
        interval = f"{open_text}-{close_text.replace('+1 ', '次日')}"
        if groups and groups[-1][1] == interval:
            groups[-1][0].append(day)
        else:
            groups.append(([day], interval))
    if len(groups) == 1:
        return f"每天 {groups[0][1]}"
    return "；".join(
        f"{days[0] if len(days) == 1 else f'{days[0]}至{days[-1]}'} {interval}"
        for days, interval in groups
    )


def _project_hours_for_model(row: dict[str, Any]) -> dict[str, Any]:
    hours: dict[str, Any] = {}
    start_raw = row.get("start_time")
    end_raw = row.get("end_time")
    if isinstance(start_raw, (int, float, str)) and start_raw != "":
        hours["start_time"] = start_raw
    if isinstance(end_raw, (int, float, str)) and end_raw != "":
        hours["end_time"] = end_raw
    weekly_text = _weekly_hours_text(row.get("opening_hours"))
    if weekly_text is not None:
        hours["opening_hours_text"] = weekly_text
    elif isinstance(row.get("opening_hours"), list) and row.get("opening_hours"):
        # Non-canonical weekly data: keep the raw array rather than dropping it.
        hours["opening_hours"] = row["opening_hours"]

    start_hour = _coerce_float(start_raw)
    end_hour = _coerce_float(end_raw)
    if start_hour is not None and end_hour is not None:
        hours["open_overnight"] = end_hour >= 24 or end_hour < start_hour
    elif isinstance(row.get("opening_hours"), list):
        hours["open_overnight"] = any(
            "+1 " in str(item.get("close") or "")
            for item in row["opening_hours"]
            if isinstance(item, dict)
        )
    return hours


def _project_arcade_for_model(
    raw: Any,
    *,
    detail: bool,
    full_comment: bool = True,
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    fields = _MODEL_ARCADE_DETAIL_FIELDS if detail else _MODEL_ARCADE_FIELDS
    projected: dict[str, Any] = {}
    for key in fields:
        value = raw.get(key)
        if value not in (None, "", [], {}):
            projected[key] = value
    if detail:
        comment = _clip_text(raw.get("comment"), limit=None if full_comment else 120)
        if comment is not None:
            projected["comment"] = comment
    return projected or None


def _project_shop_for_model(
    row: Any,
    *,
    detail: bool = False,
    include_fields: Any = None,
) -> Any:
    """Return a compact, LLM-facing projection of one shop row.

    Full raw rows (including ``raw``, ``_search_blob``, ``image_thumb``, etc.)
    stay in ``Artifact`` storage for UI/map rendering and payload mapping; the
    model only gets lightweight fields by default. Heavy sections are included
    only when requested through ``include_fields`` (or when ``detail`` asks for
    everything, as single-shop ``shop_id`` queries do).
    """
    if not isinstance(row, dict):
        return row
    included, full = _resolve_include_fields(include_fields, unrestricted=detail)
    projected: dict[str, Any] = {}
    for key in _MODEL_SHOP_FIELDS:
        value = row.get(key)
        if value not in (None, "", [], {}):
            projected[key] = value
    if "hours" in included:
        projected.update(_project_hours_for_model(row))
    if "comment" in included:
        comment = _clip_text(row.get("comment"), limit=None if full else 240)
        if comment is not None:
            projected["comment"] = comment
    if "transport" in included:
        transport = _clip_text(row.get("transport"), limit=None)
        if transport is not None:
            projected["transport"] = transport
    arcades_raw = row.get("arcades")
    if isinstance(arcades_raw, list) and arcades_raw:
        limit = 16
        arcade_detail = "arcades_detail" in included
        arcades = [
            item
            for item in (
                _project_arcade_for_model(entry, detail=arcade_detail, full_comment=full)
                for entry in arcades_raw[:limit]
            )
            if item is not None
        ]
        if arcades:
            projected["arcades"] = arcades
        if len(arcades_raw) > limit:
            projected["arcades_truncated"] = True
            projected["arcades_total"] = len(arcades_raw)
    return projected


def execute(context: ToolContext, args: dict[str, Any]) -> ToolOutcome:
    """Normalize region filters and execute the store-backed shop query."""
    tool = context.require("db_query_tool")

    shop_id = args.get("shop_id")
    if shop_id is not None:
        shop = _with_shop_id(tool.get_shop(shop_id))
        raw_include = args.get("include_fields")
        # A single-shop lookup defaults to every detail section; an explicit
        # ``include_fields`` (including ``[]``) narrows the projection.
        explicit_include = raw_include is not None
        artifacts = ()
        if isinstance(shop, dict):
            artifacts = (
                Artifact(
                    "shop",
                    shop,
                    display=True,
                    scope="turn",
                    invalidates=("selected_shops", "destination"),
                ),
                Artifact(
                    "search_candidates",
                    [shop],
                    scope="turn",
                    promote=False,
                    append=True,
                    append_key="id",
                ),
            )
        return ToolOutcome(
            output={
                "shop": _project_shop_for_model(
                    shop,
                    detail=not explicit_include,
                    include_fields=raw_include,
                )
            },
            artifacts=artifacts,
        )

    province_code, province_name = as_region_code_or_name(
        args.get("province_code"),
        args.get("province_name"),
    )
    city_code, city_name = as_region_code_or_name(
        args.get("city_code"),
        args.get("city_name"),
    )
    county_code, county_name = as_region_code_or_name(
        args.get("county_code"),
        args.get("county_name"),
    )
    country_code = args.get("country_code")
    if isinstance(country_code, str):
        country_code = country_code.strip().upper() or None
    else:
        country_code = None

    sort_by = str(args.get("sort_by") or "default")
    sort_order = str(args.get("sort_order") or "desc")
    sort_title_name = args.get("sort_title_name")
    origin_lng = args.get("origin_lng")
    origin_lat = args.get("origin_lat")
    origin_coord_system = str(args.get("origin_coord_system") or "wgs84")
    if sort_by == "title_quantity" and not (sort_title_name or "").strip():
        keyword = (args.get("keyword") or "").strip()
        if keyword:
            parts = [part for part in re.split(r"\s+", keyword) if part]
            if parts:
                sort_title_name = parts[-1]

    rows, total = tool.search_shops(
        keyword=args.get("keyword"),
        shop_name=args.get("shop_name"),
        title_name=args.get("title_name"),
        country_code=country_code,
        province_code=province_code,
        city_code=city_code,
        county_code=county_code,
        province_name=province_name,
        city_name=city_name,
        county_name=county_name,
        has_arcades=args.get("has_arcades"),
        page=int(args["page"]),
        page_size=int(args["page_size"]),
        sort_by=sort_by,
        sort_order=sort_order,
        sort_title_name=sort_title_name,
        origin_lng=origin_lng,
        origin_lat=origin_lat,
        origin_coord_system=origin_coord_system,
    )
    logger.info(
        "db_query_tool.filters has_keyword=%s has_shop_name=%s has_title_name=%s country_code=%s has_region=%s has_sort=%s has_origin=%s page=%s page_size=%s total=%s",
        bool(args.get("keyword")),
        bool(args.get("shop_name")),
        bool(args.get("title_name")),
        country_code,
        bool(province_code or city_code or county_code or province_name or city_name or county_name),
        bool(sort_by or sort_order or sort_title_name),
        origin_lng is not None and origin_lat is not None,
        int(args["page"]),
        int(args["page_size"]),
        total,
    )
    rows = [_with_shop_id(row) for row in rows]
    rows, removed_outliers = _apply_geo_outlier_filter(rows, origin_lng, origin_lat)
    if removed_outliers:
        sample = []
        for row, distance_km in removed_outliers[:5]:
            sample.append({
                "id": row.get("id"),
                "distance_km": round(distance_km, 1),
            })
        logger.info(
            "db_query_tool.geo_outliers removed=%s sample=%s",
            len(removed_outliers),
            sample,
        )
    query_summary = {
        key: value
        for key, value in {
            "keyword": args.get("keyword"),
            "shop_name": args.get("shop_name"),
            "title_name": args.get("title_name"),
            "country_code": country_code,
            "province_code": province_code,
            "city_code": city_code,
            "county_code": county_code,
            "province_name": province_name,
            "city_name": city_name,
            "county_name": county_name,
            "has_arcades": args.get("has_arcades"),
            "sort_by": sort_by,
            "sort_order": sort_order,
            "sort_title_name": sort_title_name,
            "origin_lng": origin_lng,
            "origin_lat": origin_lat,
            "origin_coord_system": origin_coord_system if origin_lng is not None and origin_lat is not None else None,
            "page": args["page"],
            "page_size": args["page_size"],
        }.items()
        if value not in (None, "")
    }
    return ToolOutcome(
        output={
            "shops": [
                _project_shop_for_model(
                    row,
                    detail=False,
                    include_fields=args.get("include_fields"),
                )
                for row in rows
            ],
            "total": total,
            "geo_outliers_removed": len(removed_outliers),
            "query": query_summary,
        },
        artifacts=(
            Artifact(
                "shops",
                rows,
                display=True,
                scope="session",
                invalidates=("selected_shops", "shop", "destination"),
            ),
            Artifact(
                "search_candidates",
                rows,
                scope="turn",
                promote=False,
                append=True,
                append_key="id",
            ),
            Artifact("total", total, scope="session"),
        ),
    )
