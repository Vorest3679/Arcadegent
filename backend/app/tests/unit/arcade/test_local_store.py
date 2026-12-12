"""Unit tests for local JSONL-backed store filtering and region indexes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.infra.db.local import LocalArcadeStore
from app.services.geo.coordinate_transform import wgs84_to_gcj02 as _wgs84_to_gcj02


def _write_rows(path: Path) -> None:
    rows = [
        {
            "source": "bemanicn",
            "id": 1,
            "source_url": "https://map.bemanicn.com/s/1",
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
            "source_url": "https://map.bemanicn.com/s/2",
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
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False))
            handle.write("\n")


def test_filter_by_keyword_and_region(tmp_path: Path) -> None:
    data_path = tmp_path / "shops.jsonl"
    _write_rows(data_path)
    store = LocalArcadeStore.from_jsonl(data_path)

    page, total = store.list_shops(
        keyword="maimai",
        province_code="110000000000",
        city_code=None,
        county_code=None,
        has_arcades=True,
        page=1,
        page_size=10,
    )
    assert total == 1
    assert page[0]["id"] == 1


def test_regions_index(tmp_path: Path) -> None:
    data_path = tmp_path / "shops.jsonl"
    _write_rows(data_path)
    store = LocalArcadeStore.from_jsonl(data_path)

    provinces = store.list_provinces()
    assert {row["code"] for row in provinces} == {"110000000000", "310000000000"}

    cities = store.list_cities("110000000000")
    assert len(cities) == 1
    assert cities[0]["name"] == "Beijing"


def test_keyword_can_match_city_and_title_terms(tmp_path: Path) -> None:
    data_path = tmp_path / "shops_city_title.jsonl"
    row = {
        "source": "bemanicn",
        "id": 9,
        "source_url": "https://map.bemanicn.com/s/9",
        "name": "GZ Arcade",
        "address": "Tianhe",
        "province_code": "440000000000",
        "province_name": "\u5e7f\u4e1c",
        "city_code": "440100000000",
        "city_name": "\u5e7f\u5dde",
        "county_code": "440106000000",
        "county_name": "\u5929\u6cb3\u533a",
        "updated_at": "2026-02-21T00:00:00Z",
        "arcades": [{"title_name": "maimai", "quantity": 3}],
    }
    with data_path.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False))
        handle.write("\n")

    store = LocalArcadeStore.from_jsonl(data_path)
    page, total = store.list_shops(
        keyword="\u5e7f\u5dde maimai",
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=True,
        page=1,
        page_size=10,
    )
    assert total == 1
    assert page[0]["id"] == 9


def test_filter_by_city_name_accepts_suffix_variants(tmp_path: Path) -> None:
    data_path = tmp_path / "shops_city_filter.jsonl"
    row = {
        "source": "bemanicn",
        "id": 11,
        "source_url": "https://map.bemanicn.com/s/11",
        "name": "City Filter Arcade",
        "address": "Tianhe",
        "province_code": "440000000000",
        "province_name": "\u5e7f\u4e1c\u7701",
        "city_code": "440100000000",
        "city_name": "\u5e7f\u5dde\u5e02",
        "county_code": "440106000000",
        "county_name": "\u5929\u6cb3\u533a",
        "updated_at": "2026-02-21T00:00:00Z",
        "arcades": [{"title_name": "maimai", "quantity": 1}],
    }
    with data_path.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False))
        handle.write("\n")

    store = LocalArcadeStore.from_jsonl(data_path)
    page_one, total_one = store.list_shops(
        keyword="maimai",
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=True,
        page=1,
        page_size=10,
        city_name="\u5e7f\u5dde",
    )
    page_two, total_two = store.list_shops(
        keyword="maimai",
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=True,
        page=1,
        page_size=10,
        city_name="\u5e7f\u5dde\u5e02",
    )

    assert total_one == 1
    assert total_two == 1
    assert page_one[0]["id"] == 11
    assert page_two[0]["id"] == 11


def test_sort_by_specific_title_quantity_supports_asc_and_desc(tmp_path: Path) -> None:
    data_path = tmp_path / "shops_sort_title.jsonl"
    rows = [
        {
            "source": "bemanicn",
            "id": 1,
            "source_url": "https://map.bemanicn.com/s/1",
            "name": "Alpha",
            "province_code": "110000000000",
            "province_name": "Beijing",
            "city_code": "110100000000",
            "city_name": "Beijing",
            "county_code": "110101000000",
            "county_name": "Dongcheng",
            "updated_at": "2026-02-20T00:00:00Z",
            "arcades": [
                {"title_name": "maimai", "quantity": 2},
                {"title_name": "sdvx", "quantity": 1},
            ],
        },
        {
            "source": "bemanicn",
            "id": 2,
            "source_url": "https://map.bemanicn.com/s/2",
            "name": "Beta",
            "province_code": "110000000000",
            "province_name": "Beijing",
            "city_code": "110100000000",
            "city_name": "Beijing",
            "county_code": "110101000000",
            "county_name": "Dongcheng",
            "updated_at": "2026-02-21T00:00:00Z",
            "arcades": [{"title_name": "maimai", "quantity": 5}],
        },
        {
            "source": "bemanicn",
            "id": 3,
            "source_url": "https://map.bemanicn.com/s/3",
            "name": "Gamma",
            "province_code": "110000000000",
            "province_name": "Beijing",
            "city_code": "110100000000",
            "city_name": "Beijing",
            "county_code": "110101000000",
            "county_name": "Dongcheng",
            "updated_at": "2026-02-19T00:00:00Z",
            "arcades": [{"title_name": "sdvx", "quantity": 4}],
        },
    ]
    with data_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False))
            handle.write("\n")

    store = LocalArcadeStore.from_jsonl(data_path)

    maimai_desc, total_desc = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=True,
        page=1,
        page_size=10,
        sort_by="title_quantity",
        sort_order="desc",
        sort_title_name="maimai",
    )
    assert total_desc == 3
    assert [row["id"] for row in maimai_desc] == [2, 1, 3]

    sdvx_asc, total_asc = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=True,
        page=1,
        page_size=10,
        sort_by="title_quantity",
        sort_order="asc",
        sort_title_name="sdvx",
    )
    assert total_asc == 3
    assert [row["id"] for row in sdvx_asc] == [2, 1, 3]


def test_title_quantity_sort_matches_common_title_aliases(tmp_path: Path) -> None:
    data_path = tmp_path / "shops_sort_title_alias.jsonl"
    rows = [
        {
            "source": "bemanicn",
            "id": 1,
            "source_url": "https://map.bemanicn.com/s/1",
            "name": "Alpha",
            "arcades": [{"title_name": "maimai DX", "quantity": 4}],
        },
        {
            "source": "bemanicn",
            "id": 2,
            "source_url": "https://map.bemanicn.com/s/2",
            "name": "Beta",
            "arcades": [{"title_name": "舞萌DX", "quantity": 2}],
        },
        {
            "source": "bemanicn",
            "id": 3,
            "source_url": "https://map.bemanicn.com/s/3",
            "name": "Gamma",
            "arcades": [{"title_name": "SOUND VOLTEX EXCEED GEAR", "quantity": 5}],
        },
    ]
    with data_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False))
            handle.write("\n")

    store = LocalArcadeStore.from_jsonl(data_path)

    maimai_desc, _ = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=True,
        page=1,
        page_size=10,
        sort_by="title_quantity",
        sort_order="desc",
        sort_title_name="maimai",
    )
    assert [row["id"] for row in maimai_desc] == [1, 2, 3]

    sdvx_desc, _ = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=True,
        page=1,
        page_size=10,
        sort_by="title_quantity",
        sort_order="desc",
        sort_title_name="sdvx",
    )
    assert [row["id"] for row in sdvx_desc] == [3, 2, 1]


def test_sort_by_distance_adds_distance_and_keeps_unmapped_rows_last(tmp_path: Path) -> None:
    data_path = tmp_path / "shops_sort_distance.jsonl"
    rows = [
        {
            "source": "bemanicn",
            "id": 1,
            "source_url": "https://map.bemanicn.com/s/1",
            "name": "Near",
            "longitude_wgs84": 116.397428,
            "latitude_wgs84": 39.90923,
            "arcades": [{"title_name": "maimai", "quantity": 1}],
        },
        {
            "source": "bemanicn",
            "id": 2,
            "source_url": "https://map.bemanicn.com/s/2",
            "name": "Far",
            "longitude_wgs84": 116.407428,
            "latitude_wgs84": 39.91923,
            "arcades": [{"title_name": "maimai", "quantity": 1}],
        },
        {
            "source": "bemanicn",
            "id": 3,
            "source_url": "https://map.bemanicn.com/s/3",
            "name": "Unmapped",
            "arcades": [{"title_name": "maimai", "quantity": 1}],
        },
    ]
    with data_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False))
            handle.write("\n")

    store = LocalArcadeStore.from_jsonl(data_path)
    nearest, total = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=True,
        page=1,
        page_size=10,
        sort_by="distance",
        sort_order="asc",
        origin_lng=116.397428,
        origin_lat=39.90923,
        origin_coord_system="wgs84",
    )
    assert total == 3
    assert [row["id"] for row in nearest] == [1, 2, 3]
    assert nearest[0]["distance_m"] == 0
    assert nearest[1]["distance_m"] > nearest[0]["distance_m"]
    assert "distance_m" not in nearest[2]

    farthest, _ = store.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=True,
        page=1,
        page_size=10,
        sort_by="distance",
        sort_order="desc",
        origin_lng=116.397428,
        origin_lat=39.90923,
        origin_coord_system="wgs84",
    )
    assert [row["id"] for row in farthest] == [2, 1, 3]


def test_distance_sort_converts_catalog_gcj02_to_browser_wgs84(tmp_path: Path) -> None:
    data_path = tmp_path / "shops_mixed_coordinate_systems.jsonl"
    wgs_lng, wgs_lat = 116.397428, 39.90923
    gcj_lng, gcj_lat = _wgs84_to_gcj02(wgs_lng, wgs_lat)
    rows = [
        {"source": "bemanicn", "id": 1, "source_url": "https://map.bemanicn.com/s/1", "name": "Same point",
         "longitude_gcj02": gcj_lng, "latitude_gcj02": gcj_lat, "arcades": [{"title_name": "maimai"}]},
        {"source": "bemanicn", "id": 2, "source_url": "https://map.bemanicn.com/s/2", "name": "Far point",
         "longitude_gcj02": gcj_lng + 0.02, "latitude_gcj02": gcj_lat, "arcades": [{"title_name": "maimai"}]},
    ]
    with data_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")

    shops, _ = LocalArcadeStore.from_jsonl(data_path).list_shops(
        keyword=None, province_code=None, city_code=None, county_code=None, has_arcades=True,
        page=1, page_size=10, sort_by="distance", sort_order="asc",
        origin_lng=wgs_lng, origin_lat=wgs_lat, origin_coord_system="wgs84",
    )
    assert [shop["id"] for shop in shops] == [1, 2]
    assert shops[0]["distance_m"] < 10


def test_cross_language_title_normalization_and_country_cities(tmp_path: Path) -> None:
    data_path = tmp_path / "shops_global.jsonl"
    rows = [
        {
            "source": "nearcade",
            "id": 10000010,
            "name": "Akihabara Arcade",
            "country_code": "JP",
            "province_code": "JP-13",
            "province_name": "东京都",
            "city_code": "JP:64500",
            "city_name": "东京",
            "region_path": [
                {"id": "JP", "level": "country", "name_zh": "日本", "name_en": "Japan"},
            ],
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
            "region_path": [
                {"id": "JP", "level": "country", "name_zh": "日本", "name_en": "Japan"},
            ],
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
            "region_path": [
                {"id": "US", "level": "country", "name_zh": "美国", "name_en": "United States"},
            ],
            "arcades": [
                {"title_name": "Taiko no Tatsujin", "quantity": 1},
                {"title_name": "Dance", "quantity": 2},
            ],
        },
    ]
    data_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    store = LocalArcadeStore.from_jsonl(data_path)

    # Taiko matches CN/JP/EN variants.
    taiko_shops, taiko_total = store.list_shops(
        keyword=None, title_name="太鼓之达人", province_code=None, city_code=None, county_code=None,
        has_arcades=True, page=1, page_size=10,
    )
    assert taiko_total == 2
    assert {s["id"] for s in taiko_shops} == {10000010, 10000012}

    # Ongeki, GITADORA, Project DIVA, and DDR aliases match overseas entries.
    for query_title, expected_id in [
        ("音击", 10000010),
        ("GD DrumMania", 10000010),
        ("Project DIVA Arcade", 10000010),
        ("DanceDanceRevolution", 10000012),
        ("maimai DX", 10000011),
    ]:
        matched, total = store.list_shops(
            keyword=None, title_name=query_title, province_code=None, city_code=None, county_code=None,
            has_arcades=True, page=1, page_size=10,
        )
        assert total == 1 and matched[0]["id"] == expected_id, query_title

    # Countries and country-level cities are ordered by shop count descending.
    assert [(c["code"], c["count"]) for c in store.list_countries()] == [("JP", 2), ("US", 1)]
    assert store.list_cities(country_code="JP") == [{"code": "JP:64500", "name": "东京", "count": 2}]


def test_single_pair_coordinates_map_gcj02_wgs84_and_missing(tmp_path: Path) -> None:
    data_path = tmp_path / "public_dataset_coords.jsonl"
    rows = [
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
    ]
    data_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")

    store = LocalArcadeStore.from_jsonl(data_path)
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
    data_path = tmp_path / "filters.jsonl"
    rows = [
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
    ]
    data_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    store = LocalArcadeStore.from_jsonl(data_path)
    base = dict(keyword=None, province_code=None, city_code=None, county_code=None, has_arcades=None, page=1, page_size=10)

    assert [s["id"] for s in store.list_shops(**{**base, "county_name": "黄浦区", "has_arcades": True})[0]] == [1]
    assert [s["id"] for s in store.list_shops(**{**base, "city_name": "上海", "has_arcades": False})[0]] == [3]
    assert [s["id"] for s in store.list_shops(**{**base, "shop_name": "Alpha Arcade"})[0]] == [1]

    page1, total1 = store.list_shops(**{**base, "city_name": "上海", "title_name": "maimai", "page": 1, "page_size": 1})
    page2, total2 = store.list_shops(**{**base, "city_name": "上海", "title_name": "maimai", "page": 2, "page_size": 1})
    page3, total3 = store.list_shops(**{**base, "city_name": "上海", "title_name": "maimai", "page": 3, "page_size": 1})
    assert (total1, total2, total3) == (2, 2, 2)
    assert ([s["id"] for s in page1], [s["id"] for s in page2], page3) == ([1], [2], [])
