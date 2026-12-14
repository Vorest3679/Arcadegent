"""Unit tests for ``db_query_tool`` compact projection and ``include_fields``."""

from __future__ import annotations

import json
from typing import Any

from app.agent.tools.spec import ToolContext
from app.domain.arcade.tools.executors.db_query import execute

_HOURS = [
    {"day": day, "open": "10:00", "close": "+1 02:00"}
    for day in ("mon", "tue", "wed", "thu", "fri")
] + [
    {"day": "sat", "open": "09:00", "close": "23:00"},
    {"day": "sun", "open": "09:00", "close": "23:00"},
]

_ARCADE_COMMENT = "机台评论" + "细" * 200
_SHOP_COMMENT = "店铺评论" + "长" * 300


def _shop(shop_id: int = 1, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": shop_id,
        "source": "test",
        "name": f"测试机厅{shop_id}",
        "country_code": "CN",
        "province_code": "440000000000",
        "province_name": "广东",
        "city_code": "440100000000",
        "city_name": "广州",
        "county_code": "440106000000",
        "county_name": "天河",
        "address": "天河路 1 号",
        "url": "https://example.com/arcade/1",
        "type": "arcade",
        "status": "open",
        "pay_type": "coin",
        "ea_status": "supported",
        "coord_system": "gcj02",
        "longitude_gcj02": 113.3,
        "latitude_gcj02": 23.1,
        "longitude_wgs84": 113.29,
        "latitude_wgs84": 23.1,
        "distance_m": 520,
        "arcade_count": 2,
        "price": 1.5,
        "start_time": 10,
        "end_time": 26,
        "opening_hours": _HOURS,
        "transport": "地铁 3 号线石牌桥站 B 出口",
        "comment": _SHOP_COMMENT,
        "arcades": [
            {
                "title_name": "maimai",
                "quantity": 2,
                "version": "PRiSM PLUS",
                "coin": 2,
                "eacoin": 1,
                "comment": _ARCADE_COMMENT,
            },
            {
                "title_name": "CHUNITHM",
                "quantity": 1,
                "version": "X-VERSE",
                "coin": 3,
                "eacoin": None,
                "comment": "机况良好",
            },
        ],
    }
    row.update(overrides)
    return row


class _FakeDBQueryTool:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def search_shops(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        return list(self._rows), len(self._rows)

    def get_shop(self, shop_id: int) -> dict[str, Any] | None:
        return next((row for row in self._rows if row.get("id") == shop_id), None)


def _context(rows: list[dict[str, Any]]) -> ToolContext:
    tool = _FakeDBQueryTool(rows)
    return ToolContext(lambda name: tool if name == "db_query_tool" else None)


def _list_output(rows: list[dict[str, Any]], **overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {"page": 1, "page_size": 10}
    args.update(overrides)
    return execute(_context(rows), args).output


def _shop_output(rows: list[dict[str, Any]], **overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {"shop_id": rows[0]["id"], "page": 1, "page_size": 5}
    args.update(overrides)
    return execute(_context(rows), args).output["shop"]


class TestDefaultListProjection:
    def test_keeps_lightweight_skeleton_only(self) -> None:
        shop = _list_output([_shop()])["shops"][0]
        assert shop["id"] == 1
        assert shop["source"] == "test"
        assert shop["name"] == "测试机厅1"
        assert shop["country_code"] == "CN"
        assert shop["province_code"] == "440000000000"
        assert shop["province_name"] == "广东"
        assert shop["city_code"] == "440100000000"
        assert shop["county_code"] == "440106000000"
        assert shop["address"] == "天河路 1 号"
        assert shop["longitude_gcj02"] == 113.3
        assert shop["latitude_wgs84"] == 23.1
        assert shop["distance_m"] == 520
        assert shop["arcade_count"] == 2
        assert shop["price"] == 1.5

    def test_drops_heavy_sections(self) -> None:
        shop = _list_output([_shop()])["shops"][0]
        for key in ("comment", "transport", "opening_hours", "opening_hours_text",
                    "start_time", "end_time", "url", "type", "status", "pay_type", "ea_status"):
            assert key not in shop, key

    def test_arcades_only_have_title_and_quantity(self) -> None:
        shop = _list_output([_shop()])["shops"][0]
        assert shop["arcades"] == [
            {"title_name": "maimai", "quantity": 2},
            {"title_name": "CHUNITHM", "quantity": 1},
        ]

    def test_page_of_ten_stays_within_tool_message_budget(self) -> None:
        rows = [
            _shop(
                index + 1,
                arcades=[
                    {
                        "title_name": f"title-{slot}",
                        "quantity": slot,
                        "version": "x" * 40,
                        "coin": slot,
                        "eacoin": slot,
                        "comment": _ARCADE_COMMENT,
                    }
                    for slot in range(1, 6)
                ],
            )
            for index in range(10)
        ]
        payload = json.dumps(_list_output(rows), ensure_ascii=False)
        assert len(payload) < 8192


class TestIncludeHours:
    def test_includes_start_end_compressed_week_and_overnight(self) -> None:
        shop = _list_output([_shop()], include_fields=["hours"])["shops"][0]
        assert shop["start_time"] == 10
        assert shop["end_time"] == 26
        assert shop["opening_hours_text"] == (
            "周一至周五 10:00-次日02:00；周六至周日 09:00-23:00"
        )
        assert shop["open_overnight"] is True
        assert "opening_hours" not in shop
        assert "comment" not in shop
        assert "transport" not in shop

    def test_weekly_only_row_has_no_invented_start_end(self) -> None:
        row = _shop(start_time=None, end_time=None)
        shop = _list_output([row], include_fields=["hours"])["shops"][0]
        assert "start_time" not in shop
        assert "end_time" not in shop
        assert shop["opening_hours_text"].startswith("周一至周五")
        assert shop["open_overnight"] is True

    def test_noncanonical_hours_fall_back_to_raw_array(self) -> None:
        row = _shop(opening_hours=[{"day": "mon", "open": "10:00"}], start_time=None, end_time=None)
        shop = _list_output([row], include_fields=["hours"])["shops"][0]
        assert shop["opening_hours"] == [{"day": "mon", "open": "10:00"}]
        assert "opening_hours_text" not in shop


class TestIncludeArcadesDetail:
    def test_machine_fields_and_clipped_comment(self) -> None:
        shop = _list_output([_shop()], include_fields=["arcades_detail"])["shops"][0]
        arcade = shop["arcades"][0]
        assert arcade["version"] == "PRiSM PLUS"
        assert arcade["coin"] == 2
        assert arcade["eacoin"] == 1
        assert arcade["comment"] == _ARCADE_COMMENT[:120] + "…"
        assert "comment" not in shop


class TestIncludeCommentAndTransport:
    def test_comment_is_clipped_for_list_results(self) -> None:
        shop = _list_output([_shop()], include_fields=["comment"])["shops"][0]
        assert shop["comment"] == _SHOP_COMMENT[:240] + "…"
        assert "transport" not in shop

    def test_transport_only(self) -> None:
        shop = _list_output([_shop()], include_fields=["transport"])["shops"][0]
        assert shop["transport"] == "地铁 3 号线石牌桥站 B 出口"
        assert "comment" not in shop
        assert "opening_hours_text" not in shop


class TestIncludeAllAndInvalidValues:
    def test_all_includes_every_section(self) -> None:
        shop = _list_output([_shop()], include_fields=["all"])["shops"][0]
        assert shop["comment"] == _SHOP_COMMENT
        assert shop["transport"] == "地铁 3 号线石牌桥站 B 出口"
        assert shop["opening_hours_text"].startswith("周一至周五")
        assert shop["arcades"][0]["version"] == "PRiSM PLUS"
        assert shop["arcades"][0]["comment"] == _ARCADE_COMMENT

    def test_all_combined_with_other_values_is_still_all(self) -> None:
        shop = _list_output([_shop()], include_fields=["hours", "all"])["shops"][0]
        assert "comment" in shop
        assert "transport" in shop

    def test_unknown_or_malformed_values_are_ignored(self) -> None:
        for value in (["unknown"], "hours", {}, 1):
            shop = _list_output([_shop()], include_fields=value)["shops"][0]
            assert "comment" not in shop
            assert "transport" not in shop
            assert "opening_hours_text" not in shop
            assert shop["arcades"][0] == {"title_name": "maimai", "quantity": 2}


class TestShopIdProjection:
    def test_single_shop_defaults_to_all_sections(self) -> None:
        shop = _shop_output([_shop()])
        assert shop["comment"] == _SHOP_COMMENT
        assert shop["transport"] == "地铁 3 号线石牌桥站 B 出口"
        assert shop["opening_hours_text"].startswith("周一至周五")
        assert shop["arcades"][0]["comment"] == _ARCADE_COMMENT

    def test_single_shop_can_narrow_with_include_fields(self) -> None:
        shop = _shop_output([_shop()], include_fields=["hours"])
        assert "opening_hours_text" in shop
        assert "comment" not in shop
        assert "transport" not in shop
        assert shop["arcades"] == [
            {"title_name": "maimai", "quantity": 2},
            {"title_name": "CHUNITHM", "quantity": 1},
        ]

    def test_explicit_empty_include_fields_keeps_light_skeleton(self) -> None:
        shop = _shop_output([_shop()], include_fields=[])
        assert "comment" not in shop
        assert "transport" not in shop
        assert "opening_hours_text" not in shop
        assert shop["arcades"][0] == {"title_name": "maimai", "quantity": 2}
