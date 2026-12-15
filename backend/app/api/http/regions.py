"""HTTP API layer: administrative region endpoints for UI cascade filters."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_container
from app.core.container import AppContainer
from app.protocol.messages import CountryItemDto, RegionItemDto

router = APIRouter(prefix="/api/regions", tags=["regions"])


@router.get("/countries", response_model=list[CountryItemDto])
def list_countries(container: AppContainer = Depends(get_container)) -> list[CountryItemDto]:
    return [
        CountryItemDto(
            code=str(row["code"]),
            name=str(row["name"]),
            name_en=row.get("name_en"),
            count=int(row.get("count") or 0),
        )
        for row in container.store.list_countries()
    ]


@router.get("/provinces", response_model=list[RegionItemDto])
def list_provinces(
    country_code: str | None = Query(default=None, max_length=16),
    container: AppContainer = Depends(get_container),
) -> list[RegionItemDto]:
    return [
        RegionItemDto(code=str(row["code"]), name=str(row["name"]), count=row.get("count"))
        for row in container.store.list_provinces(country_code=country_code)
    ]


@router.get("/cities", response_model=list[RegionItemDto])
def list_cities(
    province_code: str | None = Query(default=None, min_length=1, max_length=32),
    country_code: str | None = Query(default=None, min_length=1, max_length=16),
    container: AppContainer = Depends(get_container),
) -> list[RegionItemDto]:
    if not province_code and not country_code:
        raise HTTPException(status_code=422, detail="province_code or country_code is required")
    rows = container.store.list_cities(province_code=province_code, country_code=country_code)
    return [RegionItemDto(code=str(row["code"]), name=str(row["name"]), count=row.get("count")) for row in rows]


@router.get("/counties", response_model=list[RegionItemDto])
def list_counties(
    city_code: str = Query(..., min_length=1, max_length=32),
    container: AppContainer = Depends(get_container),
) -> list[RegionItemDto]:
    rows = container.store.list_counties(city_code=city_code)
    return [RegionItemDto(code=str(row["code"]), name=str(row["name"]), count=row.get("count")) for row in rows]
