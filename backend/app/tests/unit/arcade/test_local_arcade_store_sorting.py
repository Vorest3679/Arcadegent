"""Unit tests for LocalArcadeStore sorting, pagination, and async endpoint fast paths."""

from __future__ import annotations

import inspect
from typing import Any

from app.api.http import chat, health, regions, speech
from app.infra.db.local.arcade_store import LoadStats, LocalArcadeStore


def _make_shop(
    shop_id: int,
    *,
    name: str = "Arcade",
    updated_at: str = "2026-01-01T00:00:00Z",
    arcades: list[dict[str, Any]] | None = None,
    lng: float | None = None,
    lat: float | None = None,
    coord_system: str = "wgs84",
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": shop_id,
        "source": "bemanicn",
        "name": f"{name}-{shop_id}",
        "country_code": "CN",
        "updated_at": updated_at,
        "arcades": arcades or [],
        "arcade_count": len(arcades or []),
    }
    if lng is not None and lat is not None:
        row[f"longitude_{coord_system}"] = lng
        row[f"latitude_{coord_system}"] = lat
    return row


def test_local_store_title_quantity_sort_uses_precomputed_quantities() -> None:
    shops = [
        _make_shop(1, arcades=[{"title_name": "maimai DX", "quantity": 2}]),
        _make_shop(2, arcades=[{"title_name": "舞萌DX", "quantity": 5}]),
        _make_shop(3, arcades=[{"title_name": "CHUNITHM", "quantity": 10}]),
        _make_shop(4, arcades=[{"title_name": "maimai", "quantity": 2}], updated_at="2026-02-01T00:00:00Z"),
    ]
    store = LocalArcadeStore(shops, stats=LoadStats(total_lines=4, loaded_rows=4, bad_lines=0))

    desc_rows, desc_total = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=1,
        page_size=2,
        sort_by="title_quantity",
        sort_order="desc",
        sort_title_name="maimai",
    )
    assert desc_total == 4
    assert [row["id"] for row in desc_rows] == [2, 4]

    asc_rows, _ = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=1,
        page_size=4,
        sort_by="title_quantity",
        sort_order="asc",
        sort_title_name="maimai",
    )
    assert [row["id"] for row in asc_rows] == [3, 1, 4, 2]


def test_local_store_distance_sort_orders_accurately_and_puts_missing_last() -> None:
    shops = [
        _make_shop(10, lng=121.4737, lat=31.2304),  # origin (0 m)
        _make_shop(11, lng=121.4837, lat=31.2304),  # ~950 m east
        _make_shop(12, lng=121.5737, lat=31.2304),  # ~9.5 km east
        _make_shop(13, lng=None, lat=None),  # missing coords -> always last
        _make_shop(14, lng=None, lat=None),  # missing coords -> always last, sorted by id
    ]
    store = LocalArcadeStore(shops, stats=LoadStats(total_lines=5, loaded_rows=5, bad_lines=0))

    asc_page1, total = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=1,
        page_size=2,
        sort_by="distance",
        sort_order="asc",
        origin_lng=121.4737,
        origin_lat=31.2304,
        origin_coord_system="wgs84",
    )
    assert total == 5
    assert [row["id"] for row in asc_page1] == [10, 11]
    assert asc_page1[0]["distance_m"] == 0
    assert 800 <= asc_page1[1]["distance_m"] <= 1100

    # Pagination crossing from geocoded shops into missing-coord shops
    asc_page2, _ = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=2,
        page_size=2,
        sort_by="distance",
        sort_order="asc",
        origin_lng=121.4737,
        origin_lat=31.2304,
        origin_coord_system="wgs84",
    )
    assert [row["id"] for row in asc_page2] == [12, 13]
    assert "distance_m" in asc_page2[0]
    assert "distance_m" not in asc_page2[1]

    desc_rows, _ = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=1,
        page_size=5,
        sort_by="distance",
        sort_order="desc",
        origin_lng=121.4737,
        origin_lat=31.2304,
        origin_coord_system="wgs84",
    )
    assert [row["id"] for row in desc_rows] == [12, 11, 10, 13, 14]


def test_lightweight_http_endpoints_are_async() -> None:
    assert inspect.iscoroutinefunction(health.health)
    assert inspect.iscoroutinefunction(chat.get_chat_config)
    assert inspect.iscoroutinefunction(chat.issue_chat_identity)
    assert inspect.iscoroutinefunction(speech.get_speech_config)
    assert inspect.iscoroutinefunction(regions.list_countries)
    assert inspect.iscoroutinefunction(regions.list_provinces)
    assert inspect.iscoroutinefunction(regions.list_cities)
    assert inspect.iscoroutinefunction(regions.list_counties)
