"""Explicit DTOs for arcade runtime-state context updates consumed by LLM stages."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ShopBasicContextDto(BaseModel):
    """Core shop facts safe to mention in concise replies."""

    id: int | None = None
    name: str | None = None
    province_name: str | None = None
    city_name: str | None = None
    county_name: str | None = None
    address: str | None = None
    url: str | None = None
    type: str | int | None = None
    status: str | int | None = None
    pay_type: str | int | None = None
    ea_status: str | int | None = None
    coord_system: str | None = None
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
    """Detailed shop payload split by section for clear, grounded answers."""

    id: int | None = None
    basic: ShopBasicContextDto
    hours: ShopHoursContextDto | None = None
    pricing: ShopPricingContextDto | None = None
    transport: ShopTransportContextDto | None = None
    arcades: list[ShopArcadeContextDto] = Field(default_factory=list)
    comment: ShopCommentContextDto | None = None


class RouteContextDto(BaseModel):
    """Normalized navigation summary block."""

    destination_id: int | None = None
    destination_name: str | None = None
    provider: str | None = None
    mode: str | None = None
    distance_m: int | None = None
    duration_s: int | None = None
    hint: str | None = None
    degraded: bool | None = None
    route_kind: str | None = None


__all__ = [
    "RouteContextDto",
    "ShopArcadeContextDto",
    "ShopBasicContextDto",
    "ShopCommentContextDto",
    "ShopDetailContextDto",
    "ShopHoursContextDto",
    "ShopPricingContextDto",
    "ShopTransportContextDto",
]
