"""HTTP API layer: administrative region endpoints for UI cascade filters."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_container
from app.core.container import AppContainer
from app.protocol.messages import CountryItemDto, RegionItemDto

router = APIRouter(prefix="/api/regions", tags=["regions"])


async def _lookup_regions(
    store: Any,
    *,
    cache_kind: str,
    cache_param: str | None,
    loader: Callable[[], list[dict[str, Any]]],
    async_loader: Callable[[], Awaitable[list[dict[str, Any]]]] | None = None,
) -> list[dict[str, Any]]:
    """Run in-memory, cached, or async region lookups; offload sync cold IO."""
    if getattr(store, "regions_in_memory", False):
        return loader()
    peek = getattr(store, "peek_cached_regions", None)
    if callable(peek):
        cached = peek(cache_kind, cache_param)
        if cached is not None:
            return cached
    if async_loader is not None:
        return await async_loader()
    return await asyncio.to_thread(loader)


@router.get("/countries", response_model=list[CountryItemDto], summary="List countries with arcade venues")
async def list_countries(container: AppContainer = Depends(get_container)) -> list[CountryItemDto]:
    alist_countries = getattr(container.store, "alist_countries", None)
    rows = await _lookup_regions(
        container.store,
        cache_kind="country",
        cache_param=None,
        loader=container.store.list_countries,
        async_loader=alist_countries if callable(alist_countries) else None,
    )
    return [
        CountryItemDto(
            code=str(row["code"]),
            name=str(row["name"]),
            name_en=row.get("name_en"),
            count=int(row.get("count") or 0),
        )
        for row in rows
    ]


@router.get("/provinces", response_model=list[RegionItemDto], summary="List provinces or states")
async def list_provinces(
    country_code: str | None = Query(default=None, max_length=16),
    container: AppContainer = Depends(get_container),
) -> list[RegionItemDto]:
    alist_provinces = getattr(container.store, "alist_provinces", None)
    rows = await _lookup_regions(
        container.store,
        cache_kind="province",
        cache_param=country_code,
        loader=lambda: container.store.list_provinces(country_code=country_code),
        async_loader=(
            (lambda: alist_provinces(country_code=country_code))
            if callable(alist_provinces)
            else None
        ),
    )
    return [
        RegionItemDto(code=str(row["code"]), name=str(row["name"]), count=row.get("count"))
        for row in rows
    ]


@router.get("/cities", response_model=list[RegionItemDto], summary="List cities by province or country")
async def list_cities(
    province_code: str | None = Query(default=None, min_length=1, max_length=32),
    country_code: str | None = Query(default=None, min_length=1, max_length=16),
    container: AppContainer = Depends(get_container),
) -> list[RegionItemDto]:
    if not province_code and not country_code:
        raise HTTPException(status_code=422, detail="province_code or country_code is required")
    if province_code:
        cache_kind = "city"
        cache_param: str | None = province_code
    else:
        cache_kind = "country_cities"
        cache_param = country_code
    alist_cities = getattr(container.store, "alist_cities", None)
    rows = await _lookup_regions(
        container.store,
        cache_kind=cache_kind,
        cache_param=cache_param,
        loader=lambda: container.store.list_cities(province_code=province_code, country_code=country_code),
        async_loader=(
            (lambda: alist_cities(province_code=province_code, country_code=country_code))
            if callable(alist_cities)
            else None
        ),
    )
    return [RegionItemDto(code=str(row["code"]), name=str(row["name"]), count=row.get("count")) for row in rows]


@router.get("/counties", response_model=list[RegionItemDto], summary="List counties or districts by city")
async def list_counties(
    city_code: str = Query(..., min_length=1, max_length=32),
    container: AppContainer = Depends(get_container),
) -> list[RegionItemDto]:
    alist_counties = getattr(container.store, "alist_counties", None)
    rows = await _lookup_regions(
        container.store,
        cache_kind="county",
        cache_param=city_code,
        loader=lambda: container.store.list_counties(city_code=city_code),
        async_loader=(
            (lambda: alist_counties(city_code=city_code))
            if callable(alist_counties)
            else None
        ),
    )
    return [RegionItemDto(code=str(row["code"]), name=str(row["name"]), count=row.get("count")) for row in rows]
