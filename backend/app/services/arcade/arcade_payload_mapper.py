"""Shared DTO mappers for geo-aware arcade and session payloads."""

from __future__ import annotations

from typing import Any, Mapping

from pydantic import ValidationError

from app.infra.db.identity import shop_id_of
from app.protocol.messages import (
    ArcadeGeoDto,
    ArcadeOpeningHoursDto,
    ArcadeShopDetailDto,
    ArcadeShopSummaryDto,
    ArcadeTitleSummaryDto,
    ClientLocationContext,
    RouteSummaryDto,
)
from app.services.arcade.arcade_comment import sanitize_comment_html
from app.services.arcade.arcade_geo_resolver import ArcadeGeoResolver


class ArcadePayloadMapper:
    """Map raw store/runtime payloads into public DTOs with geo enrichment."""

    def __init__(self, *, geo_resolver: ArcadeGeoResolver) -> None:
        self._geo_resolver = geo_resolver

    def summaries_from_rows(
        self,
        rows: list[Mapping[str, Any]],
        *,
        sync_limit: int | None = None,
        max_workers: int | None = None,
        geocode: bool = True,
    ) -> list[ArcadeShopSummaryDto]:
        """``geocode=False`` uses catalog and cached coordinates only: no request is made."""
        geo_by_key = self._geo_resolver.resolve_many(
            rows,
            sync_limit=sync_limit if geocode else 0,
            max_workers=max_workers,
        )
        return [
            self.summary_from_row(row, geo=geo_by_key.get(ArcadeGeoResolver.row_key(row)), geocode=geocode)
            for row in rows
        ]

    def summary_from_row(
        self,
        row: Mapping[str, Any],
        *,
        geo: ArcadeGeoDto | None = None,
        geocode: bool = True,
    ) -> ArcadeShopSummaryDto:
        resolved_geo = geo if geo is not None or not geocode else self._geo_resolver.resolve_one(row)
        source = str(row.get("source") or "")
        shop_id = shop_id_of(row)
        if shop_id is None:
            raise ValueError("arcade row is missing an integer id")
        return ArcadeShopSummaryDto(
            id=shop_id,
            source=source,
            country_code=self._pick_optional_str(row.get("country_code")),
            name=str(row.get("name") or "unknown arcade"),
            name_pinyin=self._pick_optional_str(row.get("name_pinyin")),
            address=self._pick_optional_str(row.get("address")),
            transport=self._pick_optional_str(row.get("transport")),
            province_code=self._pick_optional_str(row.get("province_code")),
            province_name=self._pick_optional_str(row.get("province_name")),
            city_code=self._pick_optional_str(row.get("city_code")),
            city_name=self._pick_optional_str(row.get("city_name")),
            county_code=self._pick_optional_str(row.get("county_code")),
            county_name=self._pick_optional_str(row.get("county_name")),
            status=row.get("status"),
            type=row.get("type"),
            pay_type=row.get("pay_type"),
            locked=row.get("locked"),
            ea_status=row.get("ea_status"),
            price=row.get("price"),
            start_time=row.get("start_time"),
            end_time=row.get("end_time"),
            fav_count=self._coerce_optional_int(row.get("fav_count")),
            updated_at=self._pick_optional_str(row.get("updated_at")),
            arcade_count=int(row.get("arcade_count") or 0),
            titles=self._title_summaries(row.get("arcades")),
            distance_m=self._coerce_optional_int(row.get("distance_m")),
            geo=resolved_geo,
        )

    def detail_from_row(self, row: Mapping[str, Any]) -> ArcadeShopDetailDto:
        summary = self.summary_from_row(row)
        comment = self._pick_optional_str(row.get("comment"))
        return ArcadeShopDetailDto(
            **summary.model_dump(mode="json"),
            comment=comment,
            comment_html=sanitize_comment_html(comment),
            url=self._pick_optional_str(row.get("url")),
            opening_hours=self._opening_hours(row.get("opening_hours")),
            image_thumb=row.get("image_thumb") if isinstance(row.get("image_thumb"), dict) else None,
            events=row.get("events") if isinstance(row.get("events"), list) else [],
            arcades=row.get("arcades") if isinstance(row.get("arcades"), list) else [],
            collab=row.get("collab") if isinstance(row.get("collab"), bool) else None,
            raw=row.get("raw") if isinstance(row.get("raw"), dict) else None,
        )

    def route_from_payload(self, payload: object) -> RouteSummaryDto | None:
        if not isinstance(payload, dict):
            return None
        try:
            return RouteSummaryDto.model_validate(payload)
        except Exception:
            return None

    def client_location_from_payload(self, payload: object) -> ClientLocationContext | None:
        if not isinstance(payload, dict):
            return None
        try:
            return ClientLocationContext.model_validate(payload)
        except Exception:
            return None

    def _title_summaries(self, value: object) -> list[ArcadeTitleSummaryDto]:
        if not isinstance(value, list) or not value:
            return []
        aggregated: dict[str, ArcadeTitleSummaryDto] = {}
        for raw_item in value:
            if not isinstance(raw_item, Mapping):
                continue
            title_name = self._pick_optional_str(raw_item.get("title_name"))
            if not title_name:
                continue
            quantity = self._coerce_optional_int(raw_item.get("quantity"))
            existing = aggregated.get(title_name)
            if existing is None:
                aggregated[title_name] = ArcadeTitleSummaryDto(
                    title_name=title_name,
                    quantity=quantity,
                )
            elif quantity is not None:
                prev_qty = existing.quantity or 0
                aggregated[title_name] = existing.model_copy(update={"quantity": prev_qty + quantity})
        return list(aggregated.values())

    @staticmethod
    def _opening_hours(value: object) -> list[ArcadeOpeningHoursDto] | None:
        if not isinstance(value, list) or not value:
            return None
        try:
            return [ArcadeOpeningHoursDto.model_validate(item) for item in value]
        except ValidationError:
            return None

    @staticmethod
    def _pick_optional_str(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        text = value.strip()
        return text or None

    @staticmethod
    def _coerce_optional_int(value: object) -> int | None:
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
