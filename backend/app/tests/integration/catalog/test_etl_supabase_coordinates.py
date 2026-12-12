"""Supabase sync coordinate normalization for global arcade rows."""

from __future__ import annotations

from scripts.etl.supabase_geo import extract_shop_coordinates


def test_etl_coordinates_preserve_datum_outside_mainland() -> None:
    seoul = extract_shop_coordinates(
        {
            "country_code": "KR",
            "coord_system": "wgs84",
            "longitude": 126.978,
            "latitude": 37.5665,
        }
    )
    assert (seoul["longitude_gcj02"], seoul["latitude_gcj02"]) == (126.978, 37.5665)
    assert (seoul["longitude_wgs84"], seoul["latitude_wgs84"]) == (126.978, 37.5665)

    taipei = extract_shop_coordinates(
        {
            "country_code": "CN",
            "province_code": "710000000000",
            "coord_system": "wgs84",
            "longitude": 121.565,
            "latitude": 25.033,
        }
    )
    assert (taipei["longitude_gcj02"], taipei["latitude_gcj02"]) == (121.565, 25.033)
    assert (taipei["longitude_wgs84"], taipei["latitude_wgs84"]) == (121.565, 25.033)

    hong_kong = extract_shop_coordinates(
        {
            "country_code": "CN",
            "province_code": "810000000000",
            "coord_system": "gcj02",
            "longitude": 114.169,
            "latitude": 22.319,
        }
    )
    assert (hong_kong["longitude_gcj02"], hong_kong["latitude_gcj02"]) == (114.169, 22.319)
    assert hong_kong["longitude_wgs84"] is None
    assert hong_kong["latitude_wgs84"] is None

    shanghai = extract_shop_coordinates(
        {
            "country_code": "CN",
            "province_code": "310000000000",
            "coord_system": "gcj02",
            "longitude": 121.455458,
            "latitude": 31.22933,
        }
    )
    assert (shanghai["longitude_gcj02"], shanghai["latitude_gcj02"]) == (121.455458, 31.22933)
    assert shanghai["longitude_wgs84"] is None
    assert shanghai["latitude_wgs84"] is None

    mainland_wgs = extract_shop_coordinates(
        {
            "country_code": "CN",
            "province_code": "310000000000",
            "coord_system": "wgs84",
            "longitude": 121.455458,
            "latitude": 31.22933,
        }
    )
    assert (mainland_wgs["longitude_wgs84"], mainland_wgs["latitude_wgs84"]) == (121.455458, 31.22933)
    assert mainland_wgs["longitude_gcj02"] != 121.455458
    assert mainland_wgs["latitude_gcj02"] != 31.22933

    no_coords = extract_shop_coordinates(
        {
            "country_code": "CN",
            "province_code": "310000000000",
        }
    )
    assert no_coords == {
        "longitude_gcj02": None,
        "latitude_gcj02": None,
        "longitude_wgs84": None,
        "latitude_wgs84": None,
    }
