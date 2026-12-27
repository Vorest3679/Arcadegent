"""HTTP API layer: arcade list/detail read endpoints."""

from __future__ import annotations

import asyncio
from math import ceil, isfinite
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.deps import get_container
from app.api.request_ip import extract_source_ip
from app.core.container import AppContainer
from app.protocol.messages import ArcadeShopDetailDto, PagedArcadeResponse
from app.services.security.rate_limit import RateLimitExceeded

router = APIRouter(prefix="/api/arcades", tags=["arcades"])


@router.get("", response_model=PagedArcadeResponse, summary="List and filter rhythm-game arcades")
async def list_arcades(
    http_request: Request,
    keyword: str | None = Query(default=None, max_length=128),
    shop_name: str | None = Query(default=None, max_length=128),
    title_name: str | None = Query(default=None, max_length=128),
    country_code: str | None = Query(default=None, max_length=16),
    province_code: str | None = Query(default=None, max_length=32),
    city_code: str | None = Query(default=None, max_length=32),
    county_code: str | None = Query(default=None, max_length=32),
    has_arcades: bool | None = Query(default=None),
    sort_by: Literal["default", "updated_at", "id", "arcade_count", "title_quantity", "distance"] = Query(
        default="default"
    ),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    sort_title_name: str | None = Query(default=None, max_length=128),
    origin_lng: float | None = Query(default=None, ge=-180, le=180),
    origin_lat: float | None = Query(default=None, ge=-90, le=90),
    origin_coord_system: Literal["wgs84", "gcj02"] = Query(default="wgs84"),
    page: int = Query(default=1, ge=1, le=10000),
    page_size: int = Query(default=20, ge=1, le=100),
    container: AppContainer = Depends(get_container),
) -> PagedArcadeResponse:
    if (origin_lng is not None and not isfinite(origin_lng)) or (
        origin_lat is not None and not isfinite(origin_lat)
    ):
        raise HTTPException(status_code=422, detail="invalid origin coordinates")
    source_ip = extract_source_ip(http_request)
    client_id = container.client_identity.extract_client_id(http_request)
    try:
        if client_id:
            container.arcade_list_rate_limiter.acquire(f"client:{client_id}")
            container.arcade_list_rate_limiter.acquire(
                f"ip_shared:{source_ip}",
                limit_override=container.arcade_list_rate_limiter.limit * 5,
            )
        else:
            container.arcade_list_rate_limiter.acquire(f"ip:{source_ip}")
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=429,
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    alist_shops = getattr(container.store, "alist_shops", None)
    if callable(alist_shops):
        rows, total = await alist_shops(
            keyword=keyword,
            shop_name=shop_name,
            title_name=title_name,
            country_code=country_code,
            province_code=province_code,
            city_code=city_code,
            county_code=county_code,
            has_arcades=has_arcades,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            sort_title_name=sort_title_name,
            origin_lng=origin_lng,
            origin_lat=origin_lat,
            origin_coord_system=origin_coord_system,
        )
    else:
        rows, total = await asyncio.to_thread(
            container.store.list_shops,
            keyword=keyword,
            shop_name=shop_name,
            title_name=title_name,
            country_code=country_code,
            province_code=province_code,
            city_code=city_code,
            county_code=county_code,
            has_arcades=has_arcades,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            sort_title_name=sort_title_name,
            origin_lng=origin_lng,
            origin_lat=origin_lat,
            origin_coord_system=origin_coord_system,
        )
    if container.arcade_geo_resolver.enabled and container.settings.arcade_geo_sync_limit > 0:
        items = await asyncio.to_thread(
            container.arcade_payload_mapper.summaries_from_rows,
            rows,
            sync_limit=container.settings.arcade_geo_sync_limit,
            max_workers=container.settings.arcade_geo_max_workers,
        )
    else:
        items = container.arcade_payload_mapper.summaries_from_rows(
            rows,
            sync_limit=container.settings.arcade_geo_sync_limit,
            max_workers=container.settings.arcade_geo_max_workers,
        )
    total_pages = ceil(total / page_size) if total > 0 else 0
    return PagedArcadeResponse(
        items=items,
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
    )


@router.get("/{shop_id}", response_model=ArcadeShopDetailDto, summary="Get arcade venue detail by shop ID")
async def get_arcade_detail(
    shop_id: int,
    container: AppContainer = Depends(get_container),
) -> ArcadeShopDetailDto:
    aget_shop = getattr(container.store, "aget_shop", None)
    if callable(aget_shop):
        row = await aget_shop(shop_id)
    else:
        row = await asyncio.to_thread(container.store.get_shop, shop_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"arcade {shop_id} not found")
    if container.arcade_geo_resolver.enabled:
        return await asyncio.to_thread(container.arcade_payload_mapper.detail_from_row, row)
    return container.arcade_payload_mapper.detail_from_row(row)
