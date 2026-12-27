"""PostgREST RPC payload builders, cache keys, error types, and response parsers."""

from __future__ import annotations

import json
import math
from typing import Any, Literal

import httpx

from app.infra.db.errors import (
    DEFAULT_RETRY_AFTER_SECONDS,
    ArcadeRepositoryUnavailableError,
)
from app.infra.db.identity import shop_id_of

_MAX_RETRY_AFTER_SECONDS = 30

ShopListCacheKey = tuple[
    str | None,  # keyword
    str | None,  # country_code
    str | None,  # province_code
    str | None,  # city_code
    str | None,  # county_code
    str | None,  # shop_name
    str | None,  # title_name
    str | None,  # province_name
    str | None,  # city_name
    str | None,  # county_name
    bool | None,  # has_arcades
    int,  # page
    int,  # page_size
    str,  # sort_by
    str,  # sort_order
    str | None,  # sort_title_name
    float | None,  # origin_lng
    float | None,  # origin_lat
    str | None,  # origin_coord_system
]


class SupabaseRpcError(RuntimeError):
    """Structured PostgREST RPC failure preserving HTTP status and body preview."""

    def __init__(self, function_name: str, status_code: int, message: str) -> None:
        self.function_name = function_name
        self.status_code = status_code
        self.message = message
        super().__init__(f"supabase_rpc_failed:{function_name}:{status_code}:{message}")


class SupabaseRpcUnavailableError(ArcadeRepositoryUnavailableError):
    """Transient PostgREST RPC failure (429/5xx) preserving structured status details."""

    def __init__(
        self,
        function_name: str,
        status_code: int,
        message: str,
        *,
        retry_after_seconds: int = DEFAULT_RETRY_AFTER_SECONDS,
    ) -> None:
        self.function_name = function_name
        self.status_code = status_code
        self.message = message
        super().__init__(
            f"supabase_rpc_failed:{function_name}:{status_code}:{message}",
            code="arcade_store_unavailable",
            retry_after_seconds=retry_after_seconds,
            is_timeout=status_code == 504,
        )


def with_shop_id(row: dict[str, Any]) -> dict[str, Any]:
    """Expose single-source ``source_id`` as merged catalog ``id`` without upstream refs."""
    cleaned = {
        key: value
        for key, value in row.items()
        if key not in {"source_id", "source_url", "sources", "shop_key"}
    }
    if cleaned.get("id") is not None:
        return cleaned
    shop_id = shop_id_of(row)
    return {**cleaned, "id": shop_id} if shop_id is not None else cleaned


def norm_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def norm_upper(value: str | None) -> str | None:
    stripped = norm_text(value)
    return stripped.upper() if stripped is not None else None


def parse_retry_after(header_value: str | None) -> int:
    if not header_value:
        return DEFAULT_RETRY_AFTER_SECONDS
    try:
        parsed = int(header_value.strip())
    except ValueError:
        return DEFAULT_RETRY_AFTER_SECONDS
    return max(1, min(_MAX_RETRY_AFTER_SECONDS, parsed))


def is_degradable_error(error: BaseException) -> bool:
    return isinstance(error, ArcadeRepositoryUnavailableError)


def is_missing_rpc_signature_error(error: Exception) -> bool:
    """Return True only when PostgREST reports an unknown RPC signature/function."""
    if not isinstance(error, SupabaseRpcError):
        return False
    if error.status_code not in {400, 404}:
        return False
    lowered = error.message.lower()
    return (
        "pgrst202" in lowered
        or "could not find the function" in lowered
        or ("function " in lowered and "does not exist" in lowered)
    )


def is_unsupported_region_level_error(error: Exception) -> bool:
    """Return True only when a legacy region RPC rejects a newly added level."""
    if is_missing_rpc_signature_error(error):
        return True
    if not isinstance(error, SupabaseRpcError):
        return False
    return error.status_code == 400 and "invalid_region_level:" in error.message.lower()


def prepare_search_shops(
    *,
    keyword: str | None,
    province_code: str | None,
    city_code: str | None,
    county_code: str | None,
    has_arcades: bool | None,
    page: int,
    page_size: int,
    country_code: str | None,
    shop_name: str | None,
    title_name: str | None,
    province_name: str | None,
    city_name: str | None,
    county_name: str | None,
    sort_by: str,
    sort_order: Literal["asc", "desc"] | str,
    sort_title_name: str | None,
    origin_lng: float | None,
    origin_lat: float | None,
    origin_coord_system: str | None,
) -> tuple[dict[str, Any], ShopListCacheKey | None, bool]:
    """Build PostgREST RPC payload and canonical cache key in one pass."""
    normalized_keyword = norm_text(keyword)
    normalized_country = norm_upper(country_code)
    normalized_shop_name = norm_text(shop_name)
    normalized_title_name = norm_text(title_name)
    rpc_payload: dict[str, Any] = {
        "p_keyword": normalized_keyword,
        "p_province_code": province_code,
        "p_city_code": city_code,
        "p_county_code": county_code,
        "p_province_name": province_name,
        "p_city_name": city_name,
        "p_county_name": county_name,
        "p_has_arcades": has_arcades,
        "p_page": page,
        "p_page_size": page_size,
        "p_sort_by": sort_by,
        "p_sort_order": sort_order,
        "p_sort_title_name": sort_title_name,
        "p_origin_lng": origin_lng,
        "p_origin_lat": origin_lat,
        "p_origin_coord_system": origin_coord_system,
    }
    if normalized_country is not None:
        rpc_payload["p_country_code"] = normalized_country
    if normalized_shop_name is not None:
        rpc_payload["p_shop_name"] = normalized_shop_name
    if normalized_title_name is not None:
        rpc_payload["p_title_name"] = normalized_title_name

    has_origin = origin_lng is not None or origin_lat is not None
    if (origin_lng is not None and not math.isfinite(origin_lng)) or (
        origin_lat is not None and not math.isfinite(origin_lat)
    ):
        return rpc_payload, None, has_origin

    # Derive the cache key strictly from the values sent in ``rpc_payload`` so
    # empty strings (e.g. ``province_code=""``) never collide with ``None``.
    cache_key: ShopListCacheKey = (
        rpc_payload["p_keyword"],
        rpc_payload.get("p_country_code"),
        rpc_payload["p_province_code"],
        rpc_payload["p_city_code"],
        rpc_payload["p_county_code"],
        rpc_payload.get("p_shop_name"),
        rpc_payload.get("p_title_name"),
        rpc_payload["p_province_name"],
        rpc_payload["p_city_name"],
        rpc_payload["p_county_name"],
        rpc_payload["p_has_arcades"],
        rpc_payload["p_page"],
        rpc_payload["p_page_size"],
        rpc_payload["p_sort_by"],
        str(rpc_payload["p_sort_order"]),
        rpc_payload["p_sort_title_name"],
        rpc_payload["p_origin_lng"],
        rpc_payload["p_origin_lat"],
        rpc_payload["p_origin_coord_system"] if has_origin else None,
    )
    return rpc_payload, cache_key, has_origin


def build_search_shops_fallback_payload(
    rpc_payload: dict[str, Any],
    exc: SupabaseRpcError,
    *,
    keyword: str | None,
    shop_name: str | None,
    title_name: str | None,
) -> dict[str, Any]:
    if not is_missing_rpc_signature_error(exc):
        raise exc
    if "p_country_code" in rpc_payload:
        raise RuntimeError(
            "supabase_rpc_country_filter_unsupported:arcadegent_search_shops:"
            "apply migration 20261204_000001_global_regions_and_titles.sql"
        ) from exc
    if "p_shop_name" not in rpc_payload and "p_title_name" not in rpc_payload:
        raise exc
    fallback_payload = dict(rpc_payload)
    fallback_payload.pop("p_shop_name", None)
    fallback_payload.pop("p_title_name", None)
    fallback_payload["p_keyword"] = " ".join(
        dict.fromkeys(
            term.strip()
            for term in (keyword, shop_name, title_name)
            if isinstance(term, str) and term.strip()
        )
    )
    return fallback_payload


def parse_rpc_response(function_name: str, response: httpx.Response) -> Any:
    if response.status_code >= 400:
        message = response.text[:500]
        if response.status_code == 429 or response.status_code >= 500:
            raise SupabaseRpcUnavailableError(
                function_name,
                response.status_code,
                message,
                retry_after_seconds=parse_retry_after(response.headers.get("Retry-After")),
            )
        raise SupabaseRpcError(function_name, response.status_code, message)
    if not response.content:
        return None
    return response.json()


def translate_request_error(
    function_name: str, exc: httpx.RequestError
) -> ArcadeRepositoryUnavailableError:
    """Convert httpx timeout or transport failures into a typed availability error."""
    if isinstance(exc, httpx.TimeoutException):
        return ArcadeRepositoryUnavailableError(
            f"supabase_rpc_timeout:{function_name}",
            code="arcade_store_timeout",
            retry_after_seconds=DEFAULT_RETRY_AFTER_SECONDS,
            is_timeout=True,
        )
    return ArcadeRepositoryUnavailableError(
        f"supabase_rpc_network_error:{function_name}:{type(exc).__name__}",
        code="arcade_store_unavailable",
        retry_after_seconds=DEFAULT_RETRY_AFTER_SECONDS,
    )


def parse_health_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise RuntimeError("supabase_rpc_invalid_response:arcadegent_data_health")
    result = dict(payload)
    result.setdefault("backend", "supabase")
    return result


def parse_search_shops_response(payload: Any) -> tuple[list[dict[str, Any]], int]:
    if not isinstance(payload, dict):
        raise RuntimeError(
            f"supabase_rpc_invalid_response:arcadegent_search_shops:{type(payload).__name__}"
        )
    rows = payload.get("rows")
    total = payload.get("total")
    if not isinstance(rows, list) or not isinstance(total, int):
        preview = json.dumps(payload, ensure_ascii=False)[:500]
        raise RuntimeError(
            f"supabase_rpc_invalid_shape:arcadegent_search_shops:{preview}"
        )
    return [with_shop_id(row) for row in rows if isinstance(row, dict)], total


def parse_shop_detail_response(payload: Any) -> dict[str, Any] | None:
    if payload is None:
        return None
    if not isinstance(payload, dict):
        raise RuntimeError("supabase_rpc_invalid_response:arcadegent_get_shop")
    return with_shop_id(payload)


def parse_countries_payload(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise RuntimeError("supabase_rpc_invalid_response:arcadegent_list_regions")
    countries: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        code = item.get("code")
        name = item.get("name")
        if isinstance(code, str) and isinstance(name, str):
            countries.append(
                {
                    "code": code,
                    "name": name,
                    "name_en": item.get("name_en") if isinstance(item.get("name_en"), str) else None,
                    "count": int(item.get("count") or 0),
                }
            )
    return countries


def parse_regions_payload(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise RuntimeError("supabase_rpc_invalid_response:arcadegent_list_regions")
    regions: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        code = item.get("code")
        name = item.get("name")
        if isinstance(code, str) and isinstance(name, str):
            entry: dict[str, Any] = {"code": code, "name": name}
            if isinstance(item.get("count"), int) and not isinstance(item.get("count"), bool):
                entry["count"] = item["count"]
            regions.append(entry)
    return regions
