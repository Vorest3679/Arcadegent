"""Explicit DTOs for runtime context blocks consumed by LLM stages."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


ContextBlockKey = Literal["query", "search_catalog", "shop_details", "route"]


class ContextBlockRefDto(BaseModel):
    """Directory item describing one available context block."""

    block: ContextBlockKey
    purpose: str
    primary_fields: list[str] = Field(default_factory=list)


class SkillCatalogEntryDto(BaseModel):
    """Discovery metadata only; full instructions are activated separately."""

    name: str
    description: str


class ContextDirectoryDto(BaseModel):
    """Table-of-contents style view for available runtime context."""

    active_intent: str | None = None
    active_subagent: str | None = None
    available_blocks: list[ContextBlockRefDto] = Field(default_factory=list)
    reading_order: list[ContextBlockKey] = Field(default_factory=list)
    focus: str | None = None
    top_shop_ids: list[int] = Field(default_factory=list)
    skills: list[SkillCatalogEntryDto] = Field(default_factory=list)


class QueryContextDto(BaseModel):
    """Structured search/navigation query constraints."""

    keyword: str | None = None
    shop_name: str | None = None
    title_name: str | None = None
    country_code: str | None = None
    province_code: str | None = None
    province_name: str | None = None
    city_code: str | None = None
    city_name: str | None = None
    county_code: str | None = None
    county_name: str | None = None
    has_arcades: bool | None = None
    page: int | None = None
    page_size: int | None = None
    sort_by: str | None = None
    sort_order: str | None = None
    sort_title_name: str | None = None
    origin_lng: float | None = None
    origin_lat: float | None = None
    origin_coord_system: str | None = None


class SearchCatalogShopDto(BaseModel):
    """Lightweight shop row for ranked result catalogs."""

    id: int | None = None
    name: str | None = None
    city_name: str | None = None
    county_name: str | None = None
    arcade_count: int | None = None
    distance_m: int | None = None
    detail_sections: list[str] = Field(default_factory=list)


class SearchCatalogContextDto(BaseModel):
    """High-level search result catalog without heavy detail fields."""

    total: int | None = None
    top_shops: list[SearchCatalogShopDto] = Field(default_factory=list)


class ShopBasicContextDto(BaseModel):
    """Core shop facts safe to mention in concise replies."""

    id: int | None = None
    name: str | None = None
    province_name: str | None = None
    city_name: str | None = None
    county_name: str | None = None
    address: str | None = None
    arcade_count: int | None = None
    distance_m: int | None = None


class ShopHoursContextDto(BaseModel):
    """Business-hour facts for one shop."""

    start_time: int | float | str | None = None
    end_time: int | float | str | None = None
    hours_text: str | None = None
    open_overnight: bool | None = None


class ShopPricingContextDto(BaseModel):
    """Token pricing facts for one shop."""

    price: str | int | float | None = None
    token_price_rmb: float | None = None
    token_price_text: str | None = None


class ShopTransportContextDto(BaseModel):
    """Transport guidance block for one shop."""

    summary: str


class ShopArcadeContextDto(BaseModel):
    """Arcade title detail under one shop."""

    title_name: str | None = None
    quantity: int | None = None
    version: str | None = None
    coin: str | int | float | None = None
    eacoin: str | int | float | None = None
    base_play_price_rmb: float | None = None
    base_play_price_text: str | None = None
    comment: str | None = None


class ShopCommentContextDto(BaseModel):
    """Operator or user comment block for one shop."""

    summary: str


class ShopDetailContextDto(BaseModel):
    """Detailed shop payload split by section to reduce prompt ambiguity."""

    id: int | None = None
    basic: ShopBasicContextDto
    hours: ShopHoursContextDto | None = None
    pricing: ShopPricingContextDto | None = None
    transport: ShopTransportContextDto | None = None
    arcades: list[ShopArcadeContextDto] = Field(default_factory=list)
    comment: ShopCommentContextDto | None = None


class RouteContextDto(BaseModel):
    """Navigation block for final route explanation."""

    destination_id: int | None = None
    destination_name: str | None = None
    provider: str | None = None
    mode: str | None = None
    distance_m: int | None = None
    duration_s: int | None = None
    hint: str | None = None
    degraded: bool | None = None
    route_kind: str | None = None


class RuntimeContextPayloadDto(BaseModel):
    """Top-level context payload injected into runtime instructions."""

    directory: ContextDirectoryDto
    query: QueryContextDto | None = None
    search_catalog: SearchCatalogContextDto | None = None
    shop_details: list[ShopDetailContextDto] = Field(default_factory=list)
    route: RouteContextDto | None = None
