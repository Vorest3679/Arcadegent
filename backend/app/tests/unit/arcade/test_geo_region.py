"""Boundary and coordinate-system tests for the global map adaptation."""

from __future__ import annotations

import pytest

from app.services.geo.coordinate_transform import gcj02_to_wgs84, wgs84_to_gcj02
from app.services.geo.geo_region import is_in_gcj02_region, is_in_mainland_china


@pytest.mark.parametrize(
    ("name", "lng", "lat", "mainland", "gcj_region"),
    [
        ("Beijing", 116.4074, 39.9042, True, True),
        ("Shanghai", 121.4737, 31.2304, True, True),
        ("Guangzhou", 113.2644, 23.1291, True, True),
        ("Shenzhen Futian", 114.0579, 22.5431, True, True),
        ("Shenzhen Luohu", 114.1180, 22.5320, True, True),
        ("Shenzhen Shekou", 113.9150, 22.4820, True, True),
        ("Zhuhai Gongbei", 113.5530, 22.2160, True, True),
        ("Xiamen Island", 118.0894, 24.4798, True, True),
        ("Xiamen Gulangyu", 118.0670, 24.4440, True, True),
        ("Quanzhou Weitou", 118.5500, 24.5200, True, True),
        ("Putian Meizhou", 119.1400, 25.0700, True, True),
        ("Putian Nanri Island", 119.5000, 25.2200, True, True),
        ("Fuzhou Pingtan South", 119.7500, 25.4000, True, True),
        ("Fuzhou Pingtan Aoqian", 119.8500, 25.4500, True, True),
        ("Chengdu", 104.0665, 30.5728, True, True),
        ("Urumqi", 87.6168, 43.8256, True, True),
        ("Harbin", 126.6425, 45.7567, True, True),
        ("Tonghua Ji'an", 126.1874, 41.1247, True, True),
        ("Haikou", 110.3313, 20.0311, True, True),
        ("Sanya", 109.5119, 18.2528, True, True),
        ("Zhoushan", 122.2070, 30.0160, True, True),
        ("Hong Kong Central", 114.1694, 22.3193, False, True),
        ("Hong Kong Tuen Mun", 113.9770, 22.3910, False, True),
        ("Hong Kong Lok Ma Chau", 114.0750, 22.5150, False, True),
        ("Macao Peninsula", 113.5439, 22.1987, False, True),
        ("Macao Taipa", 113.5590, 22.1560, False, True),
        ("Kinmen", 118.3200, 24.4400, False, False),
        ("Matsu", 119.9500, 26.1500, False, False),
        ("Penghu", 119.5700, 23.5700, False, False),
        ("Taipei", 121.5654, 25.0330, False, False),
        ("Taichung", 120.6700, 24.1500, False, False),
        ("Kaohsiung", 120.3000, 22.6200, False, False),
        ("Tokyo", 139.6917, 35.6895, False, False),
        ("Osaka", 135.5023, 34.6937, False, False),
        ("Fukuoka", 130.4017, 33.5904, False, False),
        ("Seoul", 126.9780, 37.5665, False, False),
        ("Singapore", 103.8198, 1.3521, False, False),
        ("Bangkok", 100.5018, 13.7563, False, False),
        ("Ulaanbaatar", 106.9057, 47.8864, False, False),
        ("Hanoi", 105.8342, 21.0278, False, False),
        ("Pyongyang", 125.7625, 39.0392, False, False),
    ],
)
def test_region_predicates(name: str, lng: float, lat: float, mainland: bool, gcj_region: bool) -> None:
    assert is_in_mainland_china(lng, lat) is mainland, name
    assert is_in_gcj02_region(lng, lat) is gcj_region, name


def test_wgs84_to_gcj02_only_offsets_mainland() -> None:
    assert wgs84_to_gcj02(116.4074, 39.9042) != (116.4074, 39.9042)
    assert wgs84_to_gcj02(118.0894, 24.4798) != (118.0894, 24.4798)
    assert wgs84_to_gcj02(114.1694, 22.3193) == (114.1694, 22.3193)
    assert wgs84_to_gcj02(139.6917, 35.6895) == (139.6917, 35.6895)


def test_gcj02_to_wgs84_shifts_hong_kong_legacy_coordinates() -> None:
    gcj_lng, gcj_lat = 114.174727, 22.317087
    wgs_lng, wgs_lat = gcj02_to_wgs84(gcj_lng, gcj_lat)
    assert (round(wgs_lng, 5), round(wgs_lat, 5)) == (114.16976, 22.31984)
    assert is_in_mainland_china(wgs_lng, wgs_lat) is False


def test_gcj02_to_wgs84_leaves_overseas_points_untouched() -> None:
    assert gcj02_to_wgs84(139.6917, 35.6895) == (139.6917, 35.6895)
    assert gcj02_to_wgs84(121.5654, 25.0330) == (121.5654, 25.0330)
