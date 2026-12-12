from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.tests.integration.support._api_test_support import (
    _build_client,
    _build_client_with_rows,
)


def test_health_arcades_and_chat(tmp_path: Path) -> None:
    client = _build_client(tmp_path)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["session_store"]["backend"] == "memory"
    assert health.json()["session_store"]["ephemeral"] is True
    assert health.json()["session_store"]["persistent"] is False
    assert health.json()["mcp"]["enabled"] is False
    plugins = health.json()["plugins"]
    assert [(plugin["name"], plugin["trusted"]) for plugin in plugins] == [("core", True), ("arcade", False)]
    assert plugins[1]["contributions"]["hooks"] is True
    assert "route_plan_tool" in plugins[1]["contributions"]["tools"]
    assert plugins[1]["secrets"] == {
        "amap.api_key": "set",
        "global_map.geoapify_api_key": "missing",
        "global_map.tomtom_api_key": "missing",
    }
    assert "test-amap-key" not in health.text
    assert list(health.json()["tool_providers"]) == ["mcp", "core", "arcade", "runtime"]

    listing = client.get("/api/arcades", params={"keyword": "Gamma"})
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == 10

    chat_resp = client.post("/api/chat", json={"client_id": "test-client", "message": "find Gamma", "page_size": 3})
    assert chat_resp.status_code == 200
    assert chat_resp.json()["intent"] in {"search", "search_nearby"}

def test_arcade_list_enriches_geo_and_writes_cache(tmp_path: Path) -> None:
    cache_path = tmp_path / "arcade_geo_cache.json"
    row = {
        "source": "bemanicn",
        "id": 21,
        "source_url": "https://map.bemanicn.com/s/21",
        "name": "Geo Arcade",
        "address": "Nanjing Road 2500号商场2楼Geo Arcade",
        "province_code": "310000000000",
        "province_name": "Shanghai",
        "city_code": "310100000000",
        "city_name": "Shanghai",
        "county_code": "310101000000",
        "county_name": "Huangpu",
        "updated_at": "2026-04-13T00:00:00Z",
        "arcades": [{"title_name": "maimai", "quantity": 2}],
    }
    client = _build_client_with_rows(tmp_path, [row], cache_path=cache_path)
    def geocode(*, query: str, city: str | None) -> dict:
        assert query == "Shanghai Huangpu Nanjing Road 2500号"
        assert city == "Shanghai"
        base = {"province": "Shanghai", "city": "Shanghai", "district": "Huangpu", "adcode": "310101"}
        return {"status": "1", "geocodes": [
            {**base, "level": "门址", "adcode": "310102", "location": "121.1,31.1"},
            {**base, "level": "门址", "city": "Other City", "location": "121.1,31.1"},
            {**base, "level": "住宅区", "location": "121.1,31.1"},
            {**base, "level": "门址", "location": "NaN,31.1"},
            {**base, "level": "门址", "location": "121.475,31.228"},
        ]}

    client.app.state.container.arcade_geo_resolver._request_geocode = geocode  # type: ignore[method-assign]

    resp = client.get("/api/arcades")

    assert resp.status_code == 200
    body = resp.json()
    assert body["items"][0]["geo"]["gcj02"]["lng"] == 121.475
    assert cache_path.exists()

def test_arcade_list_supports_shop_name_search_without_title_matches(tmp_path: Path) -> None:
    client = _build_client_with_rows(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 31,
                "source_url": "https://map.bemanicn.com/s/31",
                "name": "星际传奇人民广场店",
                "name_pinyin": "xing-ji-chuan-qi-ren-min-guang-chang-dian",
                "arcades": [{"title_name": "SOUND VOLTEX", "quantity": 1}],
            },
            {
                "source": "bemanicn",
                "id": 32,
                "source_url": "https://map.bemanicn.com/s/32",
                "name": "Gamma Arcade",
                "arcades": [{"title_name": "maimai", "quantity": 2}],
            },
        ],
    )

    by_shop_name = client.get("/api/arcades", params={"shop_name": "星际传奇"})
    assert by_shop_name.status_code == 200
    assert by_shop_name.json()["total"] == 1
    assert by_shop_name.json()["items"][0]["id"] == 31

    by_title_as_shop_name = client.get("/api/arcades", params={"shop_name": "maimai"})
    assert by_title_as_shop_name.status_code == 200
    assert by_title_as_shop_name.json()["total"] == 0

    legacy_keyword = client.get("/api/arcades", params={"keyword": "maimai"})
    assert legacy_keyword.status_code == 200
    assert legacy_keyword.json()["total"] == 1
    assert legacy_keyword.json()["items"][0]["id"] == 32

def test_arcade_list_supports_title_name_filter(tmp_path: Path) -> None:
    client = _build_client_with_rows(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 41,
                "source_url": "https://map.bemanicn.com/s/41",
                "name": "星际传奇一号店",
                "arcades": [{"title_name": "CHUNITHM", "quantity": 1}],
            },
            {
                "source": "bemanicn",
                "id": 42,
                "source_url": "https://map.bemanicn.com/s/42",
                "name": "星际传奇二号店",
                "arcades": [{"title_name": "SOUND VOLTEX", "quantity": 1}],
            },
            {
                "source": "bemanicn",
                "id": 43,
                "source_url": "https://map.bemanicn.com/s/43",
                "name": "Delta Arcade",
                "arcades": [{"title_name": "CHUNITHM", "quantity": 1}],
            },
        ],
    )

    resp = client.get(
        "/api/arcades",
        params={"shop_name": "星际传奇", "title_name": "CHUNITHM"},
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["total"] == 1
    assert payload["items"][0]["id"] == 41

@pytest.mark.parametrize("level", ["门址", "道路", "住宅区", "未知", None])
def test_arcade_detail_returns_geo(tmp_path: Path, level: str | None) -> None:
    row = {
        "source": "bemanicn",
        "id": 22,
        "source_url": "https://map.bemanicn.com/s/22",
        "name": "Detail Geo Arcade",
        "address": "Xidan",
        "province_code": "110000000000",
        "province_name": "Beijing",
        "city_code": "110100000000",
        "city_name": "Beijing",
        "county_code": "110102000000",
        "county_name": "Xicheng",
        "updated_at": "2026-04-13T00:00:00Z",
        "arcades": [{"title_name": "CHUNITHM", "quantity": 1}],
    }
    client = _build_client_with_rows(tmp_path, [row])
    client.app.state.container.arcade_geo_resolver._request_geocode = lambda **_: {  # type: ignore[method-assign]
        "status": "1",
        "geocodes": [{"level": level, "province": "Beijing", "district": "Xicheng", "adcode": "110102", "location": "116.3974,39.9087"}],
    }

    resp = client.get("/api/arcades/22")

    assert resp.status_code == 200
    if level == "门址":
        assert resp.json()["geo"]["gcj02"]["lat"] == 39.9087
    else:
        assert resp.json()["geo"] is None


def test_arcade_detail_exposes_sanitized_comment_html(tmp_path: Path) -> None:
    original = (
        "营业时间：每日 10:00-23:00\n"
        '<a href="http://qm.qq.com/cgi-bin/qm/qr?_wv=1027&k=abc">玩家交流群</a>'
        "<script>alert(1)</script>"
    )
    row = {
        "source": "bemanicn",
        "id": 23,
        "source_url": "https://map.bemanicn.com/s/23",
        "name": "Comment Arcade",
        "comment": original,
        "arcades": [],
    }
    client = _build_client_with_rows(tmp_path, [row])

    payload = client.get("/api/arcades/23").json()

    assert payload["comment"] == original
    assert payload["comment_html"] == (
        "营业时间：每日 10:00-23:00<br />"
        '<a href="http://qm.qq.com/cgi-bin/qm/qr?_wv=1027&amp;k=abc" '
        'target="_blank" rel="noopener noreferrer">玩家交流群</a>'
    )

@pytest.mark.requires_mcp
def test_health_reports_mcp_tools_loaded_from_config_directory(tmp_path: Path) -> None:
    mcp_dir = tmp_path / "mcp_servers"
    mcp_dir.mkdir()
    fixture_server = Path(__file__).resolve().parents[2] / "fixtures" / "mock_amap_mcp_server.py"
    (mcp_dir / "amap.json").write_text(
        json.dumps(
            {
                "command": sys.executable,
                "args": [str(fixture_server)],
                "select_tools": {"route": "maps_direction_walking"},
            }
        ),
        encoding="utf-8",
    )

    client = _build_client(tmp_path, mcp_servers_dir=mcp_dir)

    health = client.get("/health")
    assert health.status_code == 200
    payload = health.json()
    assert payload["mcp"]["enabled"] is True
    assert payload["mcp"]["discovered_tool_count"] == 1
    assert payload["mcp"]["servers"]["amap"]["discovered"] is True
    assert payload["mcp"]["servers"]["amap"]["selected_route_tool"] == "mcp__amap__maps_direction_walking"
    assert payload["mcp"]["servers"]["amap"]["available_tools"] == ["mcp__amap__maps_direction_walking"]

def test_arcades_api_supports_title_quantity_sorting(tmp_path: Path) -> None:
    client = _build_client_with_rows(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 10,
                "source_url": "https://map.bemanicn.com/s/10",
                "name": "Gamma Arcade",
                "arcades": [{"title_name": "maimai", "quantity": 1}],
            },
            {
                "source": "bemanicn",
                "id": 11,
                "source_url": "https://map.bemanicn.com/s/11",
                "name": "Delta Arcade",
                "arcades": [{"title_name": "maimai", "quantity": 4}],
            },
            {
                "source": "bemanicn",
                "id": 12,
                "source_url": "https://map.bemanicn.com/s/12",
                "name": "Epsilon Arcade",
                "arcades": [{"title_name": "sdvx", "quantity": 2}],
            },
        ],
    )

    resp = client.get(
        "/api/arcades",
        params={
            "has_arcades": "true",
            "sort_by": "title_quantity",
            "sort_order": "desc",
            "sort_title_name": "maimai",
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["total"] == 3
    assert [row["id"] for row in payload["items"]] == [11, 10, 12]

def test_arcades_api_supports_distance_sorting(tmp_path: Path) -> None:
    client = _build_client_with_rows(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 10,
                "source_url": "https://map.bemanicn.com/s/10",
                "name": "Near Arcade",
                "longitude_wgs84": 116.397428,
                "latitude_wgs84": 39.90923,
                "arcades": [{"title_name": "maimai", "quantity": 1}],
            },
            {
                "source": "bemanicn",
                "id": 11,
                "source_url": "https://map.bemanicn.com/s/11",
                "name": "Far Arcade",
                "longitude_wgs84": 116.407428,
                "latitude_wgs84": 39.91923,
                "arcades": [{"title_name": "maimai", "quantity": 1}],
            },
        ],
    )

    resp = client.get(
        "/api/arcades",
        params={
            "has_arcades": "true",
            "sort_by": "distance",
            "sort_order": "asc",
            "origin_lng": 116.397428,
            "origin_lat": 39.90923,
            "origin_coord_system": "wgs84",
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["total"] == 2
    assert [row["id"] for row in payload["items"]] == [10, 11]
    assert payload["items"][0]["distance_m"] == 0


def test_arcade_list_returns_aggregated_title_summaries(tmp_path: Path) -> None:
    client = _build_client_with_rows(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 51,
                "source_url": "https://map.bemanicn.com/s/51",
                "name": "Icon Arcade",
                "arcades": [
                    {"title_name": "maimai DX", "quantity": 2, "version": "2026"},
                    {"title_name": "maimai DX", "quantity": 1, "version": "2025"},
                    {"title_name": "炸弹少女", "quantity": 1},
                ],
            }
        ],
    )

    listing = client.get("/api/arcades")
    assert listing.status_code == 200
    assert listing.json()["items"][0]["titles"] == [
        {"title_name": "maimai DX", "quantity": 3},
        {"title_name": "炸弹少女", "quantity": 1},
    ]


def test_zero_key_startup_serves_arcades_and_avoids_500(tmp_path: Path) -> None:
    from fastapi import FastAPI
    from app.api.http.arcades import router as arcades_router
    from app.api.http.chat import router as chat_router
    from app.api.http.health import router as health_router
    from app.api.http.location import router as location_router
    from app.api.http.regions import router as regions_router
    from app.api.http.speech import router as speech_router
    from app.agent.plugins import CoreConfig
    from app.core.config import Settings
    from app.core.container import build_container
    from app.domain.arcade.plugin import ArcadeConfig

    data_path = tmp_path / "public_sample.jsonl"
    data_path.write_text(
        json.dumps(
            {
                "source": "bemanicn",
                "id": 1,
                "name": "街机烈火",
                "country_code": "CN",
                "province_code": "310000000000",
                "province_name": "上海市",
                "coord_system": "gcj02",
                "longitude": 121.455458,
                "latitude": 31.22933,
                "arcades": [{"title_name": "maimai DX", "quantity": 2}],
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    mcp_dir = tmp_path / "empty_mcp"
    mcp_dir.mkdir(exist_ok=True)
    settings = Settings(
        data_jsonl_path=data_path,
        arcade_geo_cache_path=tmp_path / "geo_cache.json",
        llm_api_key="",
        asr_api_key="",
        amap_api_key="",
        tomtom_api_key="",
        geoapify_api_key="",
        supabase_url="",
        supabase_anon_key="",
        supabase_service_role_key="",
    )
    container = build_container(
        settings,
        plugin_configs={"core": CoreConfig(), "arcade": ArcadeConfig(mcp_servers_dir=mcp_dir)},
    )
    app = FastAPI()
    app.state.settings = settings
    app.state.container = container
    for router in (health_router, arcades_router, regions_router, location_router, speech_router, chat_router):
        app.include_router(router)

    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["session_store"]["backend"] == "memory"
    assert health.json()["session_store"]["ephemeral"] is True

    listing = client.get(
        "/api/arcades",
        params={"sort_by": "distance", "sort_order": "asc", "origin_lng": 121.455458, "origin_lat": 31.22933, "origin_coord_system": "gcj02"},
    )
    assert listing.status_code == 200
    assert listing.json()["items"][0]["distance_m"] == 0

    speech_cfg = client.get("/api/speech/config")
    assert speech_cfg.status_code == 200
    assert speech_cfg.json()["enabled"] is False

    rev = client.post("/api/location/reverse-geocode", json={"lng": 121.455458, "lat": 31.22933, "coord_system": "gcj02"})
    assert rev.status_code < 500

    chat = client.post("/api/chat", json={"message": "上海有哪些机厅", "client_id": "zero-key-client"})
    assert chat.status_code == 200
    assert chat.json()["reply"]

    sessions = client.get("/api/chat/sessions", params={"client_id": "zero-key-client"})
    assert sessions.status_code == 200
