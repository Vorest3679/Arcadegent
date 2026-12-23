"""Supabase-backed arcade repository using PostgREST RPC endpoints."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from copy import deepcopy
import json
import threading
import time
from typing import Any, Literal

import httpx

from app.infra.db.identity import shop_id_of
from app.infra.db.online.config import SupabaseRepositoryConfig


def _with_shop_id(row: dict[str, Any]) -> dict[str, Any]:
    """Expose the single-source ``source_id`` as the merged catalog ``id``.

    Per-row upstream refs are dropped so online and JSONL rows have the same
    ``id`` + ``source`` shape.
    """
    cleaned = {
        key: value
        for key, value in row.items()
        if key not in {"source_id", "source_url", "sources", "shop_key"}
    }
    if cleaned.get("id") is not None:
        return cleaned
    shop_id = shop_id_of(row)
    return {**cleaned, "id": shop_id} if shop_id is not None else cleaned


class _SupabaseRpcError(RuntimeError):
    """Structured PostgREST RPC failure preserving HTTP status and body preview."""

    def __init__(self, function_name: str, status_code: int, message: str) -> None:
        self.function_name = function_name
        self.status_code = status_code
        self.message = message
        super().__init__(f"supabase_rpc_failed:{function_name}:{status_code}:{message}")


def _is_missing_rpc_signature_error(error: Exception) -> bool:
    """Return True only when PostgREST reports an unknown RPC signature/function."""
    if not isinstance(error, _SupabaseRpcError):
        return False
    if error.status_code not in {400, 404}:
        return False
    lowered = error.message.lower()
    return (
        "pgrst202" in lowered
        or "could not find the function" in lowered
        or ("function " in lowered and "does not exist" in lowered)
    )


def _is_unsupported_region_level_error(error: Exception) -> bool:
    """Return True only when a legacy region RPC rejects a newly added level."""
    if _is_missing_rpc_signature_error(error):
        return True
    if not isinstance(error, _SupabaseRpcError):
        return False
    return error.status_code == 400 and "invalid_region_level:" in error.message.lower()


class SupabaseArcadeRepository:
    """Read arcade data through versioned Supabase RPC functions."""

    def __init__(
        self,
        config: SupabaseRepositoryConfig,
        *,
        client: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        base_url = config.url.rstrip("/")
        if not base_url:
            raise ValueError("supabase_url_required")
        if not config.key:
            raise ValueError("supabase_key_required")
        self._base_url = base_url
        self._key = config.key
        self._timeout = config.timeout_seconds
        self._limits = httpx.Limits(max_connections=100, max_keepalive_connections=50)
        self._client = client or httpx.Client(timeout=self._timeout, limits=self._limits)
        self._async_client: httpx.AsyncClient | None = None
        self._async_client_loop: asyncio.AbstractEventLoop | None = None
        self._region_cache_ttl = max(0.0, float(config.region_cache_ttl_seconds))
        self._clock = clock
        self._region_cache_lock = threading.Lock()
        self._region_cache: dict[tuple[str, str | None], tuple[float, list[dict[str, Any]]]] = {}

    def _get_async_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if (
            self._async_client is None
            or self._async_client.is_closed
            or self._async_client_loop is not loop
        ):
            self._async_client = httpx.AsyncClient(timeout=self._timeout, limits=self._limits)
            self._async_client_loop = loop
        return self._async_client

    async def aclose(self) -> None:
        if self._async_client is not None and not self._async_client.is_closed:
            await self._async_client.aclose()
        self._async_client = None
        self._async_client_loop = None

    def health(self) -> dict[str, Any]:
        payload = self._rpc("arcadegent_data_health", {})
        if not isinstance(payload, dict):
            raise RuntimeError("supabase_rpc_invalid_response:arcadegent_data_health")
        payload.setdefault("backend", "supabase")
        return payload

    @staticmethod
    def _build_search_shops_payload(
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
    ) -> dict[str, Any]:
        rpc_payload: dict[str, Any] = {
            "p_keyword": keyword,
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
        if country_code is not None and country_code.strip():
            rpc_payload["p_country_code"] = country_code.strip().upper()
        if shop_name is not None and shop_name.strip():
            rpc_payload["p_shop_name"] = shop_name
        if title_name is not None and title_name.strip():
            rpc_payload["p_title_name"] = title_name
        return rpc_payload

    @staticmethod
    def _build_search_shops_fallback_payload(
        rpc_payload: dict[str, Any],
        exc: _SupabaseRpcError,
        *,
        keyword: str | None,
        shop_name: str | None,
        title_name: str | None,
    ) -> dict[str, Any]:
        if not _is_missing_rpc_signature_error(exc):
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

    @staticmethod
    def _parse_search_shops_response(payload: Any) -> tuple[list[dict[str, Any]], int]:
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
        return [_with_shop_id(row) for row in rows if isinstance(row, dict)], total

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
        rpc_payload = self._build_search_shops_payload(
            keyword=keyword,
            province_code=province_code,
            city_code=city_code,
            county_code=county_code,
            has_arcades=has_arcades,
            page=page,
            page_size=page_size,
            country_code=country_code,
            shop_name=shop_name,
            title_name=title_name,
            province_name=province_name,
            city_name=city_name,
            county_name=county_name,
            sort_by=sort_by,
            sort_order=sort_order,
            sort_title_name=sort_title_name,
            origin_lng=origin_lng,
            origin_lat=origin_lat,
            origin_coord_system=origin_coord_system,
        )
        try:
            payload = self._rpc("arcadegent_search_shops", rpc_payload)
        except _SupabaseRpcError as exc:
            fallback_payload = self._build_search_shops_fallback_payload(
                rpc_payload, exc, keyword=keyword, shop_name=shop_name, title_name=title_name
            )
            payload = self._rpc("arcadegent_search_shops", fallback_payload)
        return self._parse_search_shops_response(payload)

    async def alist_shops(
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
        rpc_payload = self._build_search_shops_payload(
            keyword=keyword,
            province_code=province_code,
            city_code=city_code,
            county_code=county_code,
            has_arcades=has_arcades,
            page=page,
            page_size=page_size,
            country_code=country_code,
            shop_name=shop_name,
            title_name=title_name,
            province_name=province_name,
            city_name=city_name,
            county_name=county_name,
            sort_by=sort_by,
            sort_order=sort_order,
            sort_title_name=sort_title_name,
            origin_lng=origin_lng,
            origin_lat=origin_lat,
            origin_coord_system=origin_coord_system,
        )
        try:
            payload = await self._arun_rpc("arcadegent_search_shops", rpc_payload)
        except _SupabaseRpcError as exc:
            fallback_payload = self._build_search_shops_fallback_payload(
                rpc_payload, exc, keyword=keyword, shop_name=shop_name, title_name=title_name
            )
            payload = await self._arun_rpc("arcadegent_search_shops", fallback_payload)
        return self._parse_search_shops_response(payload)

    def get_shop(self, shop_id: int) -> dict[str, Any] | None:
        # The deployed RPC stays single-source and keys rows by ``source_id``;
        # BEMANICN ids are preserved in the merged catalog, so the lookup is
        # unchanged for the online read model.
        payload = self._rpc("arcadegent_get_shop", {"p_source_id": shop_id})
        if payload is None:
            return None
        if not isinstance(payload, dict):
            raise RuntimeError("supabase_rpc_invalid_response:arcadegent_get_shop")
        return _with_shop_id(payload)

    async def aget_shop(self, shop_id: int) -> dict[str, Any] | None:
        payload = await self._arun_rpc("arcadegent_get_shop", {"p_source_id": shop_id})
        if payload is None:
            return None
        if not isinstance(payload, dict):
            raise RuntimeError("supabase_rpc_invalid_response:arcadegent_get_shop")
        return _with_shop_id(payload)

    def list_countries(self) -> list[dict[str, Any]]:
        return self._cached_regions(("country", None), self._fetch_countries)

    def _fetch_countries(self) -> list[dict[str, Any]]:
        try:
            payload = self._rpc(
                "arcadegent_list_regions",
                {"p_level": "country", "p_parent_code": None},
            )
        except _SupabaseRpcError as exc:
            if _is_unsupported_region_level_error(exc):
                # Older deployed RPC only supports province/city/county for China.
                return [{"code": "CN", "name": "中国", "name_en": "China", "count": 0}]
            raise
        if not isinstance(payload, list):
            raise RuntimeError("supabase_rpc_invalid_response:arcadegent_list_regions")
        countries: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            code = item.get("code")
            name = item.get("name")
            if isinstance(code, str) and isinstance(name, str):
                entry: dict[str, Any] = {
                    "code": code,
                    "name": name,
                    "name_en": item.get("name_en") if isinstance(item.get("name_en"), str) else None,
                    "count": int(item.get("count") or 0),
                }
                countries.append(entry)
        return countries

    def list_provinces(self, country_code: str | None = None) -> list[dict[str, Any]]:
        parent = country_code.strip().upper() if country_code and country_code.strip() else None
        return self._cached_regions(
            ("province", parent),
            lambda: self._list_regions(level="province", parent_code=parent),
        )

    def list_cities(
        self,
        province_code: str | None = None,
        *,
        country_code: str | None = None,
    ) -> list[dict[str, Any]]:
        if province_code:
            return self._cached_regions(
                ("city", province_code),
                lambda: self._list_regions(level="city", parent_code=province_code),
            )
        if country_code and country_code.strip():
            normalized = country_code.strip().upper()
            return self._cached_regions(
                ("country_cities", normalized),
                lambda: self._fetch_country_cities(normalized),
            )
        return []

    def _fetch_country_cities(self, country_code: str) -> list[dict[str, Any]]:
        try:
            return self._list_regions(level="country_cities", parent_code=country_code)
        except _SupabaseRpcError as exc:
            if _is_unsupported_region_level_error(exc):
                return []
            raise

    def list_counties(self, city_code: str) -> list[dict[str, Any]]:
        return self._cached_regions(
            ("county", city_code),
            lambda: self._list_regions(level="county", parent_code=city_code),
        )

    def peek_cached_regions(
        self,
        kind: str,
        param: str | None = None,
    ) -> list[dict[str, Any]] | None:
        """Return a deep-copied region list from cache if fresh, else None."""
        if self._region_cache_ttl <= 0:
            return None
        normalized = param.strip().upper() if isinstance(param, str) and param.strip() and kind in {"province", "country_cities"} else param
        cache_key = (kind, normalized)
        now = self._clock()
        with self._region_cache_lock:
            cached = self._region_cache.get(cache_key)
            if cached is not None and cached[0] > now:
                return deepcopy(cached[1])
        return None

    def _cached_regions(
        self,
        cache_key: tuple[str, str | None],
        loader: Callable[[], list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        if self._region_cache_ttl <= 0:
            return loader()
        now = self._clock()
        with self._region_cache_lock:
            cached = self._region_cache.get(cache_key)
            if cached is not None and cached[0] > now:
                return deepcopy(cached[1])
        rows = loader()
        expires_at = self._clock() + self._region_cache_ttl
        with self._region_cache_lock:
            self._region_cache[cache_key] = (expires_at, deepcopy(rows))
        return rows

    def _list_regions(self, *, level: str, parent_code: str | None) -> list[dict[str, Any]]:
        payload = self._rpc(
            "arcadegent_list_regions",
            {
                "p_level": level,
                "p_parent_code": parent_code,
            },
        )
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

    def _rpc_headers(self) -> dict[str, str]:
        return {
            "apikey": self._key,
            "Authorization": f"Bearer {self._key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _parse_rpc_response(function_name: str, response: httpx.Response) -> Any:
        if response.status_code >= 400:
            message = response.text[:500]
            raise _SupabaseRpcError(function_name, response.status_code, message)
        if not response.content:
            return None
        return response.json()

    def _rpc(self, function_name: str, payload: dict[str, Any]) -> Any:
        response = self._client.post(
            f"{self._base_url}/rest/v1/rpc/{function_name}",
            headers=self._rpc_headers(),
            json=payload,
        )
        return self._parse_rpc_response(function_name, response)

    async def _arun_rpc(self, function_name: str, payload: dict[str, Any]) -> Any:
        client = self._get_async_client()
        response = await client.post(
            f"{self._base_url}/rest/v1/rpc/{function_name}",
            headers=self._rpc_headers(),
            json=payload,
        )
        return self._parse_rpc_response(function_name, response)
