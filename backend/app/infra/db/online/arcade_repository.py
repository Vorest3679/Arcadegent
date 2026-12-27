"""Supabase-backed arcade repository using PostgREST RPC endpoints."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Literal

import httpx

from app.infra.db.online.arcade_rpc import (
    ShopListCacheKey,
    SupabaseRpcError,
    build_search_shops_fallback_payload,
    is_degradable_error,
    is_unsupported_region_level_error,
    norm_upper,
    parse_countries_payload,
    parse_health_payload,
    parse_regions_payload,
    parse_rpc_response,
    parse_search_shops_response,
    parse_shop_detail_response,
    prepare_search_shops,
    translate_request_error,
)
from app.infra.db.online.config import SupabaseRepositoryConfig
from app.infra.db.online.read_cache import BoundedReadCache, MonotonicClock

_FALLBACK_CN_COUNTRIES: list[dict[str, Any]] = [
    {"code": "CN", "name": "中国", "name_en": "China", "count": 0}
]


class SupabaseArcadeRepository:
    """Read arcade data through versioned Supabase RPC functions with bounded caching."""

    def __init__(
        self,
        config: SupabaseRepositoryConfig,
        *,
        client: httpx.Client | None = None,
        async_client: httpx.AsyncClient | None = None,
        clock: MonotonicClock = time.monotonic,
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
        self._owns_sync_client = client is None
        self._client = client or httpx.Client(timeout=self._timeout, limits=self._limits)
        self._owns_async_client = async_client is None
        self._async_client: httpx.AsyncClient | None = async_client
        self._async_client_loop: asyncio.AbstractEventLoop | None = None
        self._clock = clock
        self._region_cache: BoundedReadCache[tuple[str, str | None], list[dict[str, Any]]] = (
            BoundedReadCache(
                name="regions",
                ttl_seconds=config.region_cache_ttl_seconds,
                stale_ttl_seconds=config.region_cache_stale_seconds,
                max_entries=config.region_cache_max_entries,
                stale_retry_interval_seconds=config.stale_retry_interval_seconds,
                cache_none=False,
                clock=clock,
            )
        )
        self._shop_list_cache: BoundedReadCache[
            ShopListCacheKey, tuple[list[dict[str, Any]], int]
        ] = BoundedReadCache(
            name="shop_list",
            ttl_seconds=config.shop_list_cache_ttl_seconds,
            stale_ttl_seconds=config.shop_cache_stale_seconds,
            max_entries=config.shop_list_cache_max_entries,
            stale_retry_interval_seconds=config.stale_retry_interval_seconds,
            cache_none=False,
            clock=clock,
        )
        # Keep GPS-keyed distance queries in a separate bounded cache so high-cardinality
        # user coordinates cannot evict hot region/title/keyword list entries.
        self._shop_distance_cache: BoundedReadCache[
            ShopListCacheKey, tuple[list[dict[str, Any]], int]
        ] = BoundedReadCache(
            name="shop_distance",
            ttl_seconds=config.shop_list_cache_ttl_seconds,
            stale_ttl_seconds=config.shop_cache_stale_seconds,
            max_entries=config.shop_distance_cache_max_entries,
            stale_retry_interval_seconds=config.stale_retry_interval_seconds,
            cache_none=False,
            clock=clock,
        )
        self._shop_detail_cache: BoundedReadCache[int, dict[str, Any] | None] = BoundedReadCache(
            name="shop_detail",
            ttl_seconds=config.shop_detail_cache_ttl_seconds,
            stale_ttl_seconds=config.shop_cache_stale_seconds,
            max_entries=config.shop_detail_cache_max_entries,
            stale_retry_interval_seconds=config.stale_retry_interval_seconds,
            cache_none=False,
            clock=clock,
        )

    def _get_async_client(self) -> httpx.AsyncClient:
        if not self._owns_async_client and self._async_client is not None:
            return self._async_client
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
        for cache in (
            self._region_cache,
            self._shop_list_cache,
            self._shop_distance_cache,
            self._shop_detail_cache,
        ):
            await cache.aclose()
        if (
            self._owns_async_client
            and self._async_client is not None
            and not self._async_client.is_closed
        ):
            await self._async_client.aclose()
            self._async_client = None
            self._async_client_loop = None
        if self._owns_sync_client and not self._client.is_closed:
            self._client.close()

    def cache_stats(self) -> dict[str, dict[str, int]]:
        """Return bounded read-cache metrics for internal health diagnostics."""
        return {
            "regions": self._region_cache.stats(),
            "shop_list": self._shop_list_cache.stats(),
            "shop_distance": self._shop_distance_cache.stats(),
            "shop_detail": self._shop_detail_cache.stats(),
        }

    def health(self) -> dict[str, Any]:
        return parse_health_payload(self._rpc("arcadegent_data_health", {}))

    async def ahealth(self) -> dict[str, Any]:
        return parse_health_payload(await self._arun_rpc("arcadegent_data_health", {}))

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
        rpc_payload, cache_key, has_origin = prepare_search_shops(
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

        def _load() -> tuple[list[dict[str, Any]], int]:
            try:
                payload = self._rpc("arcadegent_search_shops", rpc_payload)
            except SupabaseRpcError as exc:
                fallback = build_search_shops_fallback_payload(
                    rpc_payload,
                    exc,
                    keyword=keyword,
                    shop_name=shop_name,
                    title_name=title_name,
                )
                payload = self._rpc("arcadegent_search_shops", fallback)
            return parse_search_shops_response(payload)

        if cache_key is None:
            return _load()
        target_cache = self._shop_distance_cache if has_origin else self._shop_list_cache
        return target_cache.get_or_load_sync(
            cache_key, _load, is_degradable=is_degradable_error
        )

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
        rpc_payload, cache_key, has_origin = prepare_search_shops(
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

        async def _load() -> tuple[list[dict[str, Any]], int]:
            try:
                payload = await self._arun_rpc("arcadegent_search_shops", rpc_payload)
            except SupabaseRpcError as exc:
                fallback = build_search_shops_fallback_payload(
                    rpc_payload,
                    exc,
                    keyword=keyword,
                    shop_name=shop_name,
                    title_name=title_name,
                )
                payload = await self._arun_rpc("arcadegent_search_shops", fallback)
            return parse_search_shops_response(payload)

        if cache_key is None:
            return await _load()
        target_cache = self._shop_distance_cache if has_origin else self._shop_list_cache
        return await target_cache.get_or_load_async(
            cache_key, _load, is_degradable=is_degradable_error
        )

    def get_shop(self, shop_id: int) -> dict[str, Any] | None:
        # The deployed RPC stays single-source and keys rows by ``source_id``;
        # BEMANICN ids are preserved in the merged catalog, so the lookup is
        # unchanged for the online read model.
        return self._shop_detail_cache.get_or_load_sync(
            shop_id,
            lambda: parse_shop_detail_response(
                self._rpc("arcadegent_get_shop", {"p_source_id": shop_id})
            ),
            is_degradable=is_degradable_error,
        )

    async def aget_shop(self, shop_id: int) -> dict[str, Any] | None:
        async def _load() -> dict[str, Any] | None:
            payload = await self._arun_rpc("arcadegent_get_shop", {"p_source_id": shop_id})
            return parse_shop_detail_response(payload)

        return await self._shop_detail_cache.get_or_load_async(
            shop_id, _load, is_degradable=is_degradable_error
        )

    def list_countries(self) -> list[dict[str, Any]]:
        return self._region_cache.get_or_load_sync(
            ("country", None),
            self._fetch_countries,
            is_degradable=is_degradable_error,
        )

    async def alist_countries(self) -> list[dict[str, Any]]:
        return await self._region_cache.get_or_load_async(
            ("country", None),
            self._afetch_countries,
            is_degradable=is_degradable_error,
        )

    def _fetch_countries(self) -> list[dict[str, Any]]:
        try:
            payload = self._rpc(
                "arcadegent_list_regions", {"p_level": "country", "p_parent_code": None}
            )
        except SupabaseRpcError as exc:
            if is_unsupported_region_level_error(exc):
                return list(_FALLBACK_CN_COUNTRIES)
            raise
        return parse_countries_payload(payload)

    async def _afetch_countries(self) -> list[dict[str, Any]]:
        try:
            payload = await self._arun_rpc(
                "arcadegent_list_regions", {"p_level": "country", "p_parent_code": None}
            )
        except SupabaseRpcError as exc:
            if is_unsupported_region_level_error(exc):
                return list(_FALLBACK_CN_COUNTRIES)
            raise
        return parse_countries_payload(payload)

    def list_provinces(self, country_code: str | None = None) -> list[dict[str, Any]]:
        parent = norm_upper(country_code)
        return self._region_cache.get_or_load_sync(
            ("province", parent),
            lambda: self._list_regions(level="province", parent_code=parent),
            is_degradable=is_degradable_error,
        )

    async def alist_provinces(self, country_code: str | None = None) -> list[dict[str, Any]]:
        parent = norm_upper(country_code)
        return await self._region_cache.get_or_load_async(
            ("province", parent),
            lambda: self._alist_regions(level="province", parent_code=parent),
            is_degradable=is_degradable_error,
        )

    def list_cities(
        self,
        province_code: str | None = None,
        *,
        country_code: str | None = None,
    ) -> list[dict[str, Any]]:
        if province_code:
            return self._region_cache.get_or_load_sync(
                ("city", province_code),
                lambda: self._list_regions(level="city", parent_code=province_code),
                is_degradable=is_degradable_error,
            )
        normalized = norm_upper(country_code)
        if normalized:
            return self._region_cache.get_or_load_sync(
                ("country_cities", normalized),
                lambda: self._fetch_country_cities(normalized),
                is_degradable=is_degradable_error,
            )
        return []

    async def alist_cities(
        self,
        province_code: str | None = None,
        *,
        country_code: str | None = None,
    ) -> list[dict[str, Any]]:
        if province_code:
            return await self._region_cache.get_or_load_async(
                ("city", province_code),
                lambda: self._alist_regions(level="city", parent_code=province_code),
                is_degradable=is_degradable_error,
            )
        normalized = norm_upper(country_code)
        if normalized:
            return await self._region_cache.get_or_load_async(
                ("country_cities", normalized),
                lambda: self._afetch_country_cities(normalized),
                is_degradable=is_degradable_error,
            )
        return []

    def _fetch_country_cities(self, country_code: str) -> list[dict[str, Any]]:
        try:
            return self._list_regions(level="country_cities", parent_code=country_code)
        except SupabaseRpcError as exc:
            if is_unsupported_region_level_error(exc):
                return []
            raise

    async def _afetch_country_cities(self, country_code: str) -> list[dict[str, Any]]:
        try:
            return await self._alist_regions(level="country_cities", parent_code=country_code)
        except SupabaseRpcError as exc:
            if is_unsupported_region_level_error(exc):
                return []
            raise

    def list_counties(self, city_code: str) -> list[dict[str, Any]]:
        return self._region_cache.get_or_load_sync(
            ("county", city_code),
            lambda: self._list_regions(level="county", parent_code=city_code),
            is_degradable=is_degradable_error,
        )

    async def alist_counties(self, city_code: str) -> list[dict[str, Any]]:
        return await self._region_cache.get_or_load_async(
            ("county", city_code),
            lambda: self._alist_regions(level="county", parent_code=city_code),
            is_degradable=is_degradable_error,
        )

    def peek_cached_regions(
        self,
        kind: str,
        param: str | None = None,
    ) -> list[dict[str, Any]] | None:
        """Return a deep-copied region list from cache if fresh, else None."""
        normalized = norm_upper(param) if kind in {"province", "country_cities"} else param
        found, value = self._region_cache.peek_fresh((kind, normalized))
        return value if found else None

    def _list_regions(self, *, level: str, parent_code: str | None) -> list[dict[str, Any]]:
        payload = self._rpc(
            "arcadegent_list_regions", {"p_level": level, "p_parent_code": parent_code}
        )
        return parse_regions_payload(payload)

    async def _alist_regions(
        self, *, level: str, parent_code: str | None
    ) -> list[dict[str, Any]]:
        payload = await self._arun_rpc(
            "arcadegent_list_regions", {"p_level": level, "p_parent_code": parent_code}
        )
        return parse_regions_payload(payload)

    def _rpc_headers(self) -> dict[str, str]:
        return {
            "apikey": self._key,
            "Authorization": f"Bearer {self._key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _rpc(self, function_name: str, payload: dict[str, Any]) -> Any:
        try:
            response = self._client.post(
                f"{self._base_url}/rest/v1/rpc/{function_name}",
                headers=self._rpc_headers(),
                json=payload,
            )
        except httpx.RequestError as exc:
            raise translate_request_error(function_name, exc) from exc
        return parse_rpc_response(function_name, response)

    async def _arun_rpc(self, function_name: str, payload: dict[str, Any]) -> Any:
        client = self._get_async_client()
        try:
            response = await client.post(
                f"{self._base_url}/rest/v1/rpc/{function_name}",
                headers=self._rpc_headers(),
                json=payload,
            )
        except httpx.RequestError as exc:
            raise translate_request_error(function_name, exc) from exc
        return parse_rpc_response(function_name, response)
