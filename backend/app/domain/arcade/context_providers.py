"""Arcade domain snapshot provider for incremental ``ContextRenderer`` updates.

Extracts compact, normalized arcade state slices (``client_location``,
``request_filters``, ``shop_details``, ``route``, ``last_route_endpoints`` and
``resolved_locations``) so :class:`ContextRenderer` only appends changed keys
to the model's message history instead of rewriting the system prompt.
"""

from __future__ import annotations

from typing import Any

from app.agent.context.renderer import ContextTrigger
from app.agent.plugins import AgentDefinition
from app.agent.runtime.session_state import AgentSessionState, get_working_memory_artifact
from app.domain.arcade.context_payload import (
    RouteContextDto,
    ShopArcadeContextDto,
    ShopBasicContextDto,
    ShopCommentContextDto,
    ShopDetailContextDto,
    ShopHoursContextDto,
    ShopPricingContextDto,
    ShopTransportContextDto,
)
from app.protocol.messages import ChatRequest

_WEEKDAY_LABELS = {
    "mon": "周一",
    "tue": "周二",
    "wed": "周三",
    "thu": "周四",
    "fri": "周五",
    "sat": "周六",
    "sun": "周日",
}


class ArcadeContextProvider:
    """Produces normalized arcade runtime-state slices for delta rendering."""

    name = "arcade_state"

    def snapshot(
        self,
        *,
        state: AgentSessionState,
        request: Any,
        subagent: AgentDefinition,
        trigger: ContextTrigger,
    ) -> dict[str, Any]:
        chat_request = request if isinstance(request, ChatRequest) else None
        memory = state.working_memory
        result: dict[str, Any] = {}

        client_location = self._build_client_location(state=state, request=chat_request)
        if client_location:
            result["client_location"] = client_location

        request_filters = self._build_request_filters(request=chat_request)
        if request_filters:
            result["request_filters"] = request_filters

        # ``search_worker`` already receives projected rows directly from
        # ``db_query_tool``; omit ``shop_details`` consistently across its run
        # so it neither duplicates tool output nor emits a false clear.
        if subagent.name != "search_worker":
            shop_details = self._build_shop_details(memory)
            if shop_details:
                result["shop_details"] = shop_details

        # Workers must plan fresh routes rather than inheriting stale parent routes.
        if trigger != "worker_mount":
            route = self._build_route(memory)
            if route:
                result["route"] = route

        last_route_endpoints = self._build_last_route_endpoints(memory)
        if last_route_endpoints:
            result["last_route_endpoints"] = last_route_endpoints

        resolved_locations = self._compact_value(get_working_memory_artifact(memory, "resolved_locations"))
        if resolved_locations not in (None, "", [], {}):
            result["resolved_locations"] = resolved_locations

        return result

    def _build_client_location(
        self,
        *,
        state: AgentSessionState,
        request: ChatRequest | None,
    ) -> dict[str, Any] | None:
        raw: dict[str, Any] | None = None
        if request is not None and request.location is not None:
            raw = request.location.model_dump(mode="json", exclude_none=True)
        else:
            memory_location = get_working_memory_artifact(state.working_memory, "client_location")
            if isinstance(memory_location, dict):
                raw = dict(memory_location)
        if not raw:
            return None

        payload: dict[str, Any] = {}
        lng = self._float_or_none(raw.get("lng"))
        lat = self._float_or_none(raw.get("lat"))
        if lng is not None and lat is not None:
            coord_system = str(raw.get("coord_system") or "").strip().lower()
            if coord_system not in {"wgs84", "gcj02"}:
                coord_system = "wgs84"
            payload["lng"] = round(lng, 6)
            payload["lat"] = round(lat, 6)
            payload["coord_system"] = coord_system
        accuracy_m = self._float_or_none(raw.get("accuracy_m"))
        if accuracy_m is not None:
            payload["accuracy_m"] = round(accuracy_m)
        region_text = self._string_or_none(raw.get("region_text"))
        if region_text is None:
            region_text = self._join_location_parts(
                raw.get("province"),
                raw.get("city"),
                raw.get("district"),
                raw.get("township"),
            )
        if region_text:
            payload["region"] = region_text
        formatted_address = self._string_or_none(raw.get("formatted_address"))
        if formatted_address:
            payload["formatted_address"] = formatted_address
        return self._compact_value(payload) or None

    def _build_request_filters(self, *, request: ChatRequest | None) -> dict[str, Any] | None:
        if request is None:
            return None
        payload: dict[str, Any] = {}
        if request.shop_id is not None:
            payload["shop_id"] = request.shop_id
        keyword = self._string_or_none(request.keyword)
        if keyword is not None:
            payload["keyword"] = keyword
        province_code = self._string_or_none(request.province_code)
        if province_code is not None:
            payload["province_code"] = province_code
        city_code = self._string_or_none(request.city_code)
        if city_code is not None:
            payload["city_code"] = city_code
        county_code = self._string_or_none(request.county_code)
        if county_code is not None:
            payload["county_code"] = county_code
        if request.page_size != 5:
            payload["page_size"] = request.page_size
        return payload or None

    def _build_shop_details(self, memory: dict[str, Any]) -> list[dict[str, Any]]:
        detail_rows = self._shop_rows_from_memory(memory)[:3]
        details: list[dict[str, Any]] = []
        for row in detail_rows:
            detail = ShopDetailContextDto(
                id=self._int_or_none(row.get("id")),
                basic=ShopBasicContextDto(
                    id=self._int_or_none(row.get("id")),
                    name=self._string_or_none(row.get("name")),
                    province_name=self._string_or_none(row.get("province_name")),
                    city_name=self._string_or_none(row.get("city_name")),
                    county_name=self._string_or_none(row.get("county_name")),
                    address=self._string_or_none(row.get("address")),
                    url=self._string_or_none(row.get("url")),
                    type=self._scalar_or_none(row.get("type")),
                    status=self._scalar_or_none(row.get("status")),
                    pay_type=self._scalar_or_none(row.get("pay_type")),
                    ea_status=self._scalar_or_none(row.get("ea_status")),
                    coord_system=self._string_or_none(row.get("coord_system")),
                    arcade_count=self._int_or_none(row.get("arcade_count")),
                    distance_m=self._int_or_none(row.get("distance_m")),
                ),
                hours=self._build_hours_context(row),
                pricing=self._build_pricing_context(row),
                transport=self._build_transport_context(row),
                arcades=self._build_arcade_details(
                    row,
                    token_price_rmb=self._float_or_none(row.get("price")),
                ),
                comment=self._build_comment_context(row),
            )
            compact = self._compact_value(detail.model_dump(mode="json", exclude_none=True))
            if compact:
                details.append(compact)
        return details

    def _build_route(self, memory: dict[str, Any]) -> dict[str, Any] | None:
        route = get_working_memory_artifact(memory, "route")
        if not isinstance(route, dict):
            return None
        destination = self._primary_destination(memory)
        payload = RouteContextDto(
            destination_id=self._int_or_none(destination.get("id") if destination else None),
            destination_name=self._string_or_none(destination.get("name") if destination else None),
            provider=self._string_or_none(route.get("provider")),
            mode=self._string_or_none(route.get("mode")),
            distance_m=self._int_or_none(route.get("distance_m")),
            duration_s=self._int_or_none(route.get("duration_s")),
            hint=self._string_or_none(route.get("hint")),
            degraded=route.get("degraded") if isinstance(route.get("degraded"), bool) else None,
            route_kind=self._string_or_none(route.get("route_kind")),
        )
        compact = self._compact_value(payload.model_dump(mode="json", exclude_none=True))
        return compact or None

    def _build_last_route_endpoints(self, memory: dict[str, Any]) -> dict[str, Any] | None:
        raw = memory.get("last_route_endpoints")
        if not isinstance(raw, dict):
            return None
        compact = self._compact_value(raw)
        return compact if isinstance(compact, dict) and compact else None

    def _build_transport_context(self, row: dict[str, Any]) -> ShopTransportContextDto | None:
        transport = self._string_or_none(row.get("transport"))
        if transport is None:
            return None
        return ShopTransportContextDto(summary=transport)

    def _weekly_hours_text(self, value: Any) -> str | None:
        if not isinstance(value, list) or not value:
            return None
        groups: list[tuple[list[str], str]] = []
        for item in value:
            if not isinstance(item, dict):
                return None
            day = _WEEKDAY_LABELS.get(str(item.get("day")))
            open_text = self._string_or_none(item.get("open"))
            close_text = self._string_or_none(item.get("close"))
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
            f"{days[0] if len(days) == 1 else f'{days[0]}至{days[-1]}'} {interval}" for days, interval in groups
        )

    def _build_hours_context(self, row: dict[str, Any]) -> ShopHoursContextDto | None:
        start_raw = row.get("start_time")
        end_raw = row.get("end_time")
        start_hour = self._float_or_none(start_raw)
        end_hour = self._float_or_none(end_raw)
        weekly_text = self._weekly_hours_text(row.get("opening_hours"))
        if start_raw in (None, "") and end_raw in (None, ""):
            if weekly_text is None:
                return None
            return ShopHoursContextDto(
                hours_text=weekly_text,
                open_overnight=any(
                    "+1 " in str(item.get("close") or "")
                    for item in row.get("opening_hours") or []
                    if isinstance(item, dict)
                ),
            )

        start_text = self._format_hour(start_hour)
        end_text = self._format_hour(end_hour)
        hours_text = None
        if start_text and end_text:
            hours_text = f"{start_text}-{end_text}"
        elif start_text:
            hours_text = f"{start_text} 起"
        elif end_text:
            hours_text = f"{end_text} 止"

        open_overnight = None
        if start_hour is not None and end_hour is not None:
            open_overnight = end_hour >= 24 or end_hour < start_hour

        return ShopHoursContextDto(
            start_time=start_raw if isinstance(start_raw, (int, float, str)) else None,
            end_time=end_raw if isinstance(end_raw, (int, float, str)) else None,
            hours_text=hours_text,
            open_overnight=open_overnight,
        )

    def _build_pricing_context(self, row: dict[str, Any]) -> ShopPricingContextDto | None:
        price_raw = row.get("price")
        token_price = self._float_or_none(price_raw)
        if price_raw in (None, "") and token_price is None:
            return None
        token_price_text = f"{self._format_money(token_price)} 元/币" if token_price is not None else None
        return ShopPricingContextDto(
            price=price_raw if isinstance(price_raw, (int, float, str)) else None,
            token_price_rmb=token_price,
            token_price_text=token_price_text,
        )

    def _build_comment_context(self, row: dict[str, Any]) -> ShopCommentContextDto | None:
        comment = self._string_or_none(row.get("comment"))
        if comment is None:
            return None
        return ShopCommentContextDto(summary=comment)

    def _build_arcade_details(
        self,
        row: dict[str, Any],
        *,
        token_price_rmb: float | None,
    ) -> list[ShopArcadeContextDto]:
        items: list[ShopArcadeContextDto] = []
        for raw in row.get("arcades") or []:
            if not isinstance(raw, dict):
                continue
            coin = self._float_or_none(raw.get("coin"))
            base_play_price = None
            base_play_price_text = None
            if (
                token_price_rmb is not None
                and token_price_rmb > 0
                and coin is not None
                and coin > 0
            ):
                base_play_price = round(token_price_rmb * coin, 2)
                base_play_price_text = f"{self._format_money(base_play_price)} 元/局"
            item = ShopArcadeContextDto(
                title_name=self._string_or_none(raw.get("title_name")),
                quantity=self._int_or_none(raw.get("quantity")),
                version=self._string_or_none(raw.get("version")),
                coin=raw.get("coin") if isinstance(raw.get("coin"), (int, float, str)) else None,
                eacoin=raw.get("eacoin") if isinstance(raw.get("eacoin"), (int, float, str)) else None,
                base_play_price_rmb=base_play_price,
                base_play_price_text=base_play_price_text,
                comment=self._string_or_none(raw.get("comment")),
            )
            compact = self._compact_value(item.model_dump(mode="json", exclude_none=True))
            if compact:
                items.append(ShopArcadeContextDto.model_validate(compact))
            if len(items) >= 12:
                break
        return items

    def _shop_rows_from_memory(self, memory: dict[str, Any]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        seen: set[int | str] = set()
        selected = get_working_memory_artifact(memory, "selected_shops")
        if isinstance(selected, list):
            sources = list(selected)
        else:
            shops = get_working_memory_artifact(memory, "shops")
            shop = get_working_memory_artifact(memory, "shop")
            sources = [shop, *(shops or [])]
        for raw in sources:
            if not isinstance(raw, dict):
                continue
            shop_id = self._int_or_none(raw.get("id"))
            key: int | str = shop_id if shop_id is not None else str(raw.get("name") or "").strip().lower()
            if key == "" or key in seen:
                continue
            seen.add(key)
            rows.append(raw)
        return rows

    def _primary_destination(self, memory: dict[str, Any]) -> dict[str, Any] | None:
        destination = get_working_memory_artifact(memory, "destination")
        if isinstance(destination, dict):
            return destination
        rows = self._shop_rows_from_memory(memory)
        return rows[0] if rows else None

    @staticmethod
    def _string_or_none(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        text = value.strip()
        return text or None

    @staticmethod
    def _scalar_or_none(value: Any) -> str | int | None:
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            text = value.strip()
            return text or None
        return None

    @staticmethod
    def _int_or_none(value: Any) -> int | None:
        try:
            if value is None or value == "" or isinstance(value, bool):
                return None
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _float_or_none(value: Any) -> float | None:
        try:
            if value is None or value == "" or isinstance(value, bool):
                return None
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _format_hour(value: float | None) -> str | None:
        if value is None:
            return None
        prefix = "次日" if value >= 24 else ""
        normalized = value % 24
        hour = int(normalized)
        minute = int(round((normalized - hour) * 60))
        if minute == 60:
            hour = (hour + 1) % 24
            minute = 0
        return f"{prefix}{hour:02d}:{minute:02d}"

    @staticmethod
    def _format_money(value: float) -> str:
        return f"{value:.2f}".rstrip("0").rstrip(".")

    def _join_location_parts(self, *values: Any) -> str | None:
        parts: list[str] = []
        seen: set[str] = set()
        for value in values:
            text = self._string_or_none(value)
            if text is None or text in seen:
                continue
            seen.add(text)
            parts.append(text)
        return " / ".join(parts) if parts else None

    def _compact_value(self, value: Any) -> Any:
        if isinstance(value, dict):
            compact: dict[str, Any] = {}
            for key, item in value.items():
                normalized = self._compact_value(item)
                if normalized in (None, "", [], {}):
                    continue
                compact[str(key)] = normalized
            return compact
        if isinstance(value, list):
            compact_list = [self._compact_value(item) for item in value]
            return [item for item in compact_list if item not in (None, "", [], {})]
        return value


__all__ = ["ArcadeContextProvider"]
