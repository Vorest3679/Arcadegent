"""Unit tests for local JSONL-backed store filtering and region indexes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.infra.db.local import LocalArcadeStore
from app.services.geo.coordinate_transform import wgs84_to_gcj02 as _wgs84_to_gcj02


def _store(tmp_path: Path, rows: list[dict[str, Any]], name: str = "shops.jsonl") -> LocalArcadeStore:
    path = tmp_path / name
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return LocalArcadeStore.from_jsonl(path)


def _list(store: LocalArcadeStore, **overrides: Any) -> tuple[list[dict[str, Any]], int]:
    params: dict[str, Any] = {
        "keyword": None,
        "province_code": None,
        "city_code": None,
        "county_code": None,
        "has_arcades": None,
        "page": 1,
        "page_size": 10,
    }
    params.update(overrides)
    return store.list_shops(**params)


def _basic_rows() -> list[dict[str, Any]]:
    return [
        {
            "source": "bemanicn",
            "id": 1,
            "name": "Alpha Arcade",
            "name_pinyin": "alpha",
            "address": "Addr A",
            "province_code": "110000000000",
            "province_name": "Beijing",
            "city_code": "110100000000",
            "city_name": "Beijing",
            "county_code": "110101000000",
            "county_name": "Dongcheng",
            "updated_at": "2026-02-20T00:00:00Z",
            "arcades": [{"title_name": "maimai", "quantity": 2}],
        },
        {
            "source": "bemanicn",
            "id": 2,
            "name": "Beta",
            "address": "Addr B",
            "province_code": "310000000000",
            "province_name": "Shanghai",
            "city_code": "310100000000",
            "city_name": "Shanghai",
            "county_code": "310101000000",
            "county_name": "Huangpu",
            "updated_at": "2026-02-19T00:00:00Z",
            "arcades": [],
        },
    ]


def test_filter_by_keyword_region_and_region_indexes(tmp_path: Path) -> None:
    store = _store(tmp_path, _basic_rows())

    page, total = _list(store, keyword="maimai", province_code="110000000000", has_arcades=True)
    assert total == 1 and page[0]["id"] == 1

    assert {row["code"] for row in store.list_provinces()} == {"110000000000", "310000000000"}
    cities = store.list_cities("110000000000")
    assert len(cities) == 1 and cities[0]["name"] == "Beijing"


def test_keyword_and_city_name_accept_suffix_variants(tmp_path: Path) -> None:
    store = _store(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 9,
                "name": "GZ Arcade",
                "address": "Tianhe",
                "province_code": "440000000000",
                "province_name": "广东省",
                "city_code": "440100000000",
                "city_name": "广州市",
                "county_code": "440106000000",
                "county_name": "天河区",
                "arcades": [{"title_name": "maimai", "quantity": 3}],
            }
        ],
    )

    by_keyword, total = _list(store, keyword="广州 maimai", has_arcades=True)
    assert total == 1 and by_keyword[0]["id"] == 9

    for city in ("广州", "广州市"):
        page, count = _list(store, keyword="maimai", city_name=city, has_arcades=True)
        assert count == 1 and page[0]["id"] == 9


def test_sort_by_title_quantity_supports_direction_and_aliases(tmp_path: Path) -> None:
    store = _store(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 1,
                "name": "Alpha",
                "arcades": [
                    {"title_name": "maimai DX", "quantity": 2},
                    {"title_name": "SOUND VOLTEX EXCEED GEAR", "quantity": 1},
                ],
            },
            {
                "source": "bemanicn",
                "id": 2,
                "name": "Beta",
                "arcades": [{"title_name": "舞萌DX", "quantity": 5}],
            },
            {
                "source": "bemanicn",
                "id": 3,
                "name": "Gamma",
                "arcades": [{"title_name": "SOUND VOLTEX EXCEED GEAR", "quantity": 4}],
            },
        ],
    )

    maimai_desc, total_desc = _list(
        store, has_arcades=True, sort_by="title_quantity", sort_order="desc", sort_title_name="maimai"
    )
    assert total_desc == 3 and [row["id"] for row in maimai_desc] == [2, 1, 3]

    sdvx_asc, total_asc = _list(
        store, has_arcades=True, sort_by="title_quantity", sort_order="asc", sort_title_name="sdvx"
    )
    assert total_asc == 3 and [row["id"] for row in sdvx_asc] == [2, 1, 3]

    sdvx_desc, _ = _list(
        store, has_arcades=True, sort_by="title_quantity", sort_order="desc", sort_title_name="sdvx"
    )
    assert [row["id"] for row in sdvx_desc] == [3, 1, 2]


def test_sort_by_distance_keeps_unmapped_last_and_converts_gcj02(tmp_path: Path) -> None:
    wgs_lng, wgs_lat = 116.397428, 39.90923
    gcj_lng, gcj_lat = _wgs84_to_gcj02(wgs_lng, wgs_lat)
    store = _store(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 1,
                "name": "Near",
                "longitude_wgs84": wgs_lng,
                "latitude_wgs84": wgs_lat,
                "arcades": [{"title_name": "maimai", "quantity": 1}],
            },
            {
                "source": "bemanicn",
                "id": 2,
                "name": "Far",
                "longitude_wgs84": 116.407428,
                "latitude_wgs84": 39.91923,
                "arcades": [{"title_name": "maimai", "quantity": 1}],
            },
            {
                "source": "bemanicn",
                "id": 3,
                "name": "Unmapped",
                "arcades": [{"title_name": "maimai", "quantity": 1}],
            },
        ],
    )

    nearest, total = _list(
        store,
        has_arcades=True,
        sort_by="distance",
        sort_order="asc",
        origin_lng=wgs_lng,
        origin_lat=wgs_lat,
        origin_coord_system="wgs84",
    )
    assert total == 3 and [row["id"] for row in nearest] == [1, 2, 3]
    assert nearest[0]["distance_m"] == 0
    assert nearest[1]["distance_m"] > nearest[0]["distance_m"]
    assert "distance_m" not in nearest[2]

    farthest, _ = _list(
        store,
        has_arcades=True,
        sort_by="distance",
        sort_order="desc",
        origin_lng=wgs_lng,
        origin_lat=wgs_lat,
        origin_coord_system="wgs84",
    )
    assert [row["id"] for row in farthest] == [2, 1, 3]

    gcj_store = _store(
        tmp_path,
        [
            {"source": "bemanicn", "id": 1, "name": "Same", "longitude_gcj02": gcj_lng, "latitude_gcj02": gcj_lat,
             "arcades": [{"title_name": "maimai"}]},
            {"source": "bemanicn", "id": 2, "name": "Far", "longitude_gcj02": gcj_lng + 0.02, "latitude_gcj02": gcj_lat,
             "arcades": [{"title_name": "maimai"}]},
        ],
        name="shops_gcj02.jsonl",
    )
    gcj_shops, _ = _list(
        gcj_store,
        has_arcades=True,
        sort_by="distance",
        sort_order="asc",
        origin_lng=wgs_lng,
        origin_lat=wgs_lat,
        origin_coord_system="wgs84",
    )
    assert [shop["id"] for shop in gcj_shops] == [1, 2]
    assert gcj_shops[0]["distance_m"] < 10


def test_cross_language_title_normalization_and_country_cities(tmp_path: Path) -> None:
    store = _store(
        tmp_path,
        [
            {
                "source": "nearcade",
                "id": 10000010,
                "name": "Akihabara Arcade",
                "country_code": "JP",
                "province_code": "JP-13",
                "province_name": "东京都",
                "city_code": "JP:64500",
                "city_name": "东京",
                "region_path": [{"id": "JP", "level": "country", "name_zh": "日本", "name_en": "Japan"}],
                "arcades": [
                    {"title_name": "太鼓の達人", "quantity": 2},
                    {"title_name": "オンゲキ", "quantity": 4},
                    {"title_name": "GITADORA", "quantity": 2},
                    {"title_name": "初音ミク Project DIVA Arcade", "quantity": 1},
                ],
            },
            {
                "source": "nearcade",
                "id": 10000011,
                "name": "Tokyo Station Arcade",
                "country_code": "JP",
                "province_code": "JP-13",
                "province_name": "东京都",
                "city_code": "JP:64500",
                "city_name": "东京",
                "region_path": [{"id": "JP", "level": "country", "name_zh": "日本", "name_en": "Japan"}],
                "arcades": [{"title_name": "maimai でらっくす", "quantity": 4}],
            },
            {
                "source": "nearcade",
                "id": 10000012,
                "name": "US Nicklecade",
                "country_code": "US",
                "province_code": "US-UT",
                "province_name": "犹他州",
                "city_code": "US:125767",
                "city_name": "盐湖城",
                "region_path": [{"id": "US", "level": "country", "name_zh": "美国", "name_en": "United States"}],
                "arcades": [
                    {"title_name": "Taiko no Tatsujin", "quantity": 1},
                    {"title_name": "Dance", "quantity": 2},
                ],
            },
        ],
    )

    taiko_shops, taiko_total = _list(store, title_name="太鼓之达人", has_arcades=True)
    assert taiko_total == 2 and {s["id"] for s in taiko_shops} == {10000010, 10000012}

    for query_title, expected_id in [
        ("音击", 10000010),
        ("GD DrumMania", 10000010),
        ("Project DIVA Arcade", 10000010),
        ("DanceDanceRevolution", 10000012),
        ("maimai DX", 10000011),
    ]:
        matched, total = _list(store, title_name=query_title, has_arcades=True)
        assert total == 1 and matched[0]["id"] == expected_id, query_title

    assert [(c["code"], c["count"]) for c in store.list_countries()] == [("JP", 2), ("US", 1)]
    assert store.list_cities(country_code="JP") == [{"code": "JP:64500", "name": "东京", "count": 2}]


def test_single_pair_coordinates_map_gcj02_wgs84_and_missing(tmp_path: Path) -> None:
    store = _store(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 1,
                "name": "Shanghai GCJ02",
                "country_code": "CN",
                "province_code": "310000000000",
                "coord_system": "gcj02",
                "longitude": 121.455458,
                "latitude": 31.22933,
                "arcades": [{"title_name": "maimai DX", "quantity": 2}],
            },
            {
                "source": "nearcade",
                "id": 10000010,
                "name": "Tokyo WGS84",
                "country_code": "JP",
                "coord_system": "wgs84",
                "longitude": 139.77,
                "latitude": 35.7,
                "arcades": [{"title_name": "maimai DX", "quantity": 2}],
            },
            {
                "source": "nearcade",
                "id": 10000011,
                "name": "Unknown Location",
                "country_code": "CN",
                "arcades": [{"title_name": "maimai DX", "quantity": 1}],
            },
        ],
    )
    shanghai = store.get_shop(1)
    assert shanghai is not None
    assert (shanghai["longitude_gcj02"], shanghai["latitude_gcj02"]) == (121.455458, 31.22933)
    assert shanghai["longitude_wgs84"] is None and shanghai["latitude_wgs84"] is None

    tokyo = store.get_shop(10000010)
    assert tokyo is not None
    assert (tokyo["longitude_wgs84"], tokyo["latitude_wgs84"]) == (139.77, 35.7)
    assert tokyo["longitude_gcj02"] is None and tokyo["latitude_gcj02"] is None

    unknown = store.get_shop(10000011)
    assert unknown is not None
    assert unknown["longitude_gcj02"] is None and unknown["latitude_gcj02"] is None
    assert unknown["longitude_wgs84"] is None and unknown["latitude_wgs84"] is None


def test_missing_jsonl_file_error_includes_remediation_hint(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.jsonl"
    with pytest.raises(FileNotFoundError) as exc_info:
        LocalArcadeStore.from_jsonl(missing)
    message = str(exc_info.value)
    assert "ARCADE_DATA_JSONL" in message
    assert "ARCADE_DATA_SOURCE=supabase" in message


def test_filter_by_county_shop_name_has_arcades_false_and_pagination(tmp_path: Path) -> None:
    store = _store(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 1,
                "name": "Alpha Arcade",
                "city_name": "上海市",
                "county_name": "黄浦区",
                "arcades": [{"title_name": "maimai", "quantity": 2}],
            },
            {
                "source": "bemanicn",
                "id": 2,
                "name": "Beta Arcade",
                "city_name": "上海市",
                "county_name": "徐汇区",
                "arcades": [{"title_name": "maimai", "quantity": 4}],
            },
            {
                "source": "bemanicn",
                "id": 3,
                "name": "Empty Venue",
                "city_name": "上海市",
                "county_name": "黄浦区",
                "arcades": [],
            },
        ],
    )

    assert [s["id"] for s in _list(store, county_name="黄浦区", has_arcades=True)[0]] == [1]
    assert [s["id"] for s in _list(store, city_name="上海", has_arcades=False)[0]] == [3]
    assert [s["id"] for s in _list(store, shop_name="Alpha Arcade")[0]] == [1]

    page1, total1 = _list(store, city_name="上海", title_name="maimai", page=1, page_size=1)
    page2, total2 = _list(store, city_name="上海", title_name="maimai", page=2, page_size=1)
    page3, total3 = _list(store, city_name="上海", title_name="maimai", page=3, page_size=1)
    assert (total1, total2, total3) == (2, 2, 2)
    assert ([s["id"] for s in page1], [s["id"] for s in page2], page3) == ([1], [2], [])
