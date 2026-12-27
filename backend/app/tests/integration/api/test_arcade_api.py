from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.tests.integration.support._api_test_support import (
    _build_client,
    _build_client_with_rows,
    _write_mock_amap_mcp_config,
)


def test_health_and_basic_arcade_listing(tmp_path: Path) -> None:
    client = _build_client(tmp_path)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    internal = client.get("/internal/health")
    assert internal.status_code == 200
    assert internal.json()["status"] == "ok"
    assert internal.json()["session_store"]["backend"] == "memory"
    assert internal.json()["session_store"]["ephemeral"] is True
    assert internal.json()["session_store"]["persistent"] is False
    assert internal.json()["mcp"]["enabled"] is False
    plugins = internal.json()["plugins"]
    assert [(plugin["name"], plugin["trusted"]) for plugin in plugins] == [("core", True), ("arcade", False)]
    assert plugins[1]["contributions"]["hooks"] is True
    assert "route_plan_tool" in plugins[1]["contributions"]["tools"]
    assert plugins[1]["secrets"] == {
        "amap.api_key": "set",
        "global_map.geoapify_api_key": "missing",
        "global_map.tomtom_api_key": "missing",
    }
    assert "test-amap-key" not in internal.text
    assert list(internal.json()["tool_providers"]) == ["mcp", "core", "arcade", "runtime"]

    listing = client.get("/api/arcades", params={"keyword": "Gamma"})
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == 10


def test_arcade_list_and_detail_enrich_geo_and_write_cache(tmp_path: Path) -> None:
    cache_path = tmp_path / "arcade_geo_cache.json"
    rows = [
        {
            "source": "bemanicn",
            "id": 21,
            "name": "Geo Arcade",
            "address": "Nanjing Road",
            "province_code": "310000000000",
            "province_name": "Shanghai",
            "city_code": "310100000000",
            "city_name": "Shanghai",
            "county_code": "310101000000",
            "county_name": "Huangpu",
            "arcades": [{"title_name": "maimai", "quantity": 2}],
        },
        {
            "source": "bemanicn",
            "id": 22,
            "name": "Detail Geo Arcade",
            "address": "Xidan",
            "province_code": "110000000000",
            "province_name": "Beijing",
            "city_code": "110100000000",
            "city_name": "Beijing",
            "county_code": "110102000000",
            "county_name": "Xicheng",
            "arcades": [{"title_name": "CHUNITHM", "quantity": 1}],
        },
    ]
    client = _build_client_with_rows(tmp_path, rows, cache_path=cache_path)

    def geocode(*, query: str, city: str | None) -> dict:
        if "Nanjing Road" in query:
            assert query == "Shanghai Huangpu Nanjing Road"
            assert city == "Shanghai"
            base = {"province": "Shanghai", "city": "Shanghai", "district": "Huangpu", "adcode": "310101"}
            candidates = [
                {**base, "level": "门址", "adcode": "310102", "location": "121.1,31.1"},
                {**base, "level": "门址", "city": "Other City", "location": "121.1,31.1"},
                {**base, "level": "住宅区", "location": "121.1,31.1"},
                {**base, "level": "门址", "location": "NaN,31.1"},
                {**base, "level": "门址", "location": "121.475,31.228"},
            ]
        else:
            assert query == "Beijing Xicheng Xidan"
            assert city == "Beijing"
            base = {"province": "Beijing", "city": "Beijing", "district": "Xicheng", "adcode": "110102"}
            candidates = [{**base, "level": "门址", "location": "116.3974,39.9087"}]
        return {"status": "1", "geocodes": candidates}

    client.app.state.container.arcade_geo_resolver._request_geocode = geocode  # type: ignore[method-assign]

    listing = client.get("/api/arcades", params={"keyword": "Nanjing Road"})
    assert listing.status_code == 200
    assert listing.json()["items"][0]["geo"]["gcj02"]["lng"] == 121.475
    assert cache_path.exists()

    detail = client.get("/api/arcades/22")
    assert detail.status_code == 200
    assert detail.json()["geo"]["gcj02"]["lat"] == 39.9087


def test_arcade_list_supports_search_filters_sorting_and_title_summaries(tmp_path: Path) -> None:
    client = _build_client_with_rows(
        tmp_path,
        [
            {
                "source": "bemanicn",
                "id": 31,
                "name": "星际传奇一号店",
                "name_pinyin": "xing-ji-chuan-qi-yi-hao-dian",
                "longitude_wgs84": 116.397428,
                "latitude_wgs84": 39.90923,
                "arcades": [
                    {"title_name": "maimai DX", "quantity": 1, "version": "2026"},
                    {"title_name": "CHUNITHM", "quantity": 1},
                ],
            },
            {
                "source": "bemanicn",
                "id": 32,
                "name": "星际传奇二号店",
                "longitude_wgs84": 116.407428,
                "latitude_wgs84": 39.91923,
                "arcades": [{"title_name": "SOUND VOLTEX", "quantity": 2}],
            },
            {
                "source": "bemanicn",
                "id": 33,
                "name": "Delta Arcade",
                "arcades": [
                    {"title_name": "maimai DX", "quantity": 2, "version": "2026"},
                    {"title_name": "maimai DX", "quantity": 2, "version": "2025"},
                    {"title_name": "炸弹少女", "quantity": 1},
                ],
            },
        ],
    )

    # shop_name does not match titles, whereas legacy keyword does.
    by_shop_name = client.get("/api/arcades", params={"shop_name": "星际传奇"})
    assert by_shop_name.status_code == 200
    assert [row["id"] for row in by_shop_name.json()["items"]] == [31, 32]
    assert client.get("/api/arcades", params={"shop_name": "SOUND VOLTEX"}).json()["total"] == 0
    assert [row["id"] for row in client.get("/api/arcades", params={"keyword": "SOUND VOLTEX"}).json()["items"]] == [32]

    # Combined shop_name + title_name filter.
    combined = client.get("/api/arcades", params={"shop_name": "星际传奇", "title_name": "CHUNITHM"})
    assert combined.status_code == 200
    assert [row["id"] for row in combined.json()["items"]] == [31]

    # title_quantity sorting + aggregated title summaries.
    by_qty = client.get(
        "/api/arcades",
        params={"has_arcades": "true", "sort_by": "title_quantity", "sort_order": "desc", "sort_title_name": "maimai"},
    )
    assert by_qty.status_code == 200
    assert [row["id"] for row in by_qty.json()["items"]] == [33, 31, 32]
    assert by_qty.json()["items"][0]["titles"] == [
        {"title_name": "maimai DX", "quantity": 4},
        {"title_name": "炸弹少女", "quantity": 1},
    ]

    # distance sorting keeps nearest first and computes distance_m.
    by_dist = client.get(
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
    assert by_dist.status_code == 200
    assert [row["id"] for row in by_dist.json()["items"][:2]] == [31, 32]
    assert by_dist.json()["items"][0]["distance_m"] == 0


@pytest.mark.parametrize("level", ["门址", "道路", "住宅区", "未知", None])
def test_arcade_detail_geo_requires_precise_address_match(tmp_path: Path, level: str | None) -> None:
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
        "geocodes": [
            {
                "level": level,
                "province": "Beijing",
                "district": "Xicheng",
                "adcode": "110102",
                "location": "116.3974,39.9087",
            }
        ],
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
    row = {"source": "bemanicn", "id": 23, "name": "Comment Arcade", "comment": original, "arcades": []}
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
    client = _build_client(tmp_path, mcp_servers_dir=_write_mock_amap_mcp_config(tmp_path))

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    internal = client.get("/internal/health")
    assert internal.status_code == 200
    payload = internal.json()
    assert payload["mcp"]["enabled"] is True
    assert payload["mcp"]["discovered_tool_count"] == 1
    assert payload["mcp"]["servers"]["amap"]["discovered"] is True
    assert payload["mcp"]["servers"]["amap"]["selected_route_tool"] == "mcp__amap__maps_direction_walking"
    assert payload["mcp"]["servers"]["amap"]["available_tools"] == ["mcp__amap__maps_direction_walking"]


def test_zero_key_startup_serves_arcades_and_avoids_500(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.main import create_app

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
    for key, value in {
        "ARCADE_DATA_SOURCE": "jsonl",
        "ARCADE_DATA_JSONL": str(data_path),
        "ARCADE_GEO_CACHE_PATH": str(tmp_path / "geo_cache.json"),
        "MCP_SERVERS_DIR": str(mcp_dir),
        "SESSION_STORAGE": "auto",
        "LLM_API_KEY": "",
        "ASR_API_KEY": "",
        "AMAP_API_KEY": "",
        "TOMTOM_API_KEY": "",
        "GEOAPIFY_API_KEY": "",
        "SUPABASE_URL": "",
        "SUPABASE_ANON_KEY": "",
        "SUPABASE_SERVICE_ROLE_KEY": "",
    }.items():
        monkeypatch.setenv(key, value)

    with TestClient(create_app()) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        internal = client.get("/internal/health")
        assert internal.status_code == 200
        assert internal.json()["session_store"]["backend"] == "client"
        assert internal.json()["session_store"]["ephemeral"] is False

        capabilities = client.get("/api/capabilities")
        assert capabilities.status_code == 200
        assert capabilities.json() == {
            "session_storage": "client",
            "llm_configured": False,
            "amap_configured": False,
            "legacy_import_available": False,
        }

        listing = client.get(
            "/api/arcades",
            params={
                "sort_by": "distance",
                "sort_order": "asc",
                "origin_lng": 121.455458,
                "origin_lat": 31.22933,
                "origin_coord_system": "gcj02",
            },
        )
        assert listing.status_code == 200
        assert listing.json()["items"][0]["distance_m"] == 0

        speech_cfg = client.get("/api/speech/config")
        assert speech_cfg.status_code == 200
        assert speech_cfg.json()["enabled"] is False

        rev = client.post("/api/location/reverse-geocode", json={"lng": 121.455458, "lat": 31.22933, "coord_system": "gcj02"})
        assert rev.status_code < 500

        identity = client.post("/api/chat/identity")
        assert identity.status_code == 200
        chat = client.post("/api/chat", json={"message": "上海有哪些机厅"})
        assert chat.status_code == 200
        chat_body = chat.json()
        assert chat_body["reply"]

        sessions = client.get("/api/chat/sessions")
        assert sessions.status_code == 404
        assert sessions.json()["code"] == "session_storage_client"

        checkpoint = client.get(
            f"/api/chat/sessions/{chat_body['session_id']}/runs/{chat_body['run_id']}/checkpoint"
        )
        assert checkpoint.status_code == 200
        assert checkpoint.json()["revision"] == 1


def test_arcade_and_region_endpoints_degrade_to_503_then_stale_cache(tmp_path: Path) -> None:
    import httpx
    from app.infra.db.online import SupabaseArcadeRepository, SupabaseRepositoryConfig

    now = [100.0]
    mode = ["timeout"]

    def make_response(request: httpx.Request) -> httpx.Response:
        if mode[0] == "timeout":
            raise httpx.ReadTimeout("simulated 8.5s timeout", request=request)
        if request.url.path.endswith("/arcadegent_search_shops"):
            return httpx.Response(
                200,
                json={
                    "rows": [
                        {
                            "source": "bemanicn",
                            "source_id": 7,
                            "name": "人民广场街机烈火",
                            "province_code": "310000000000",
                            "province_name": "上海市",
                            "arcades": [{"title_name": "maimai DX", "quantity": 4}],
                        }
                    ],
                    "total": 1,
                },
            )
        if request.url.path.endswith("/arcadegent_get_shop"):
            return httpx.Response(
                200,
                json={
                    "source": "bemanicn",
                    "source_id": 7,
                    "name": "人民广场街机烈火",
                    "province_code": "310000000000",
                    "province_name": "上海市",
                    "arcades": [{"title_name": "maimai DX", "quantity": 4}],
                },
            )
        if request.url.path.endswith("/arcadegent_list_regions"):
            return httpx.Response(
                200,
                json=[{"code": "310000000000", "name": "上海市", "count": 210}],
            )
        raise AssertionError(f"unexpected path {request.url.path}")

    async def async_handler(request: httpx.Request) -> httpx.Response:
        return make_response(request)

    repo = SupabaseArcadeRepository(
        SupabaseRepositoryConfig(
            url="https://secret-upstream.supabase.co",
            key="secret-anon-key",
            region_cache_ttl_seconds=60.0,
            region_cache_stale_seconds=600.0,
            shop_list_cache_ttl_seconds=60.0,
            shop_detail_cache_ttl_seconds=60.0,
            shop_cache_stale_seconds=600.0,
        ),
        client=httpx.Client(transport=httpx.MockTransport(make_response)),
        async_client=httpx.AsyncClient(transport=httpx.MockTransport(async_handler)),
        clock=lambda: now[0],
    )

    client = _build_client(tmp_path)
    client.app.state.container.store = repo

    # Cold timeout returns recoverable 503 with Retry-After and no upstream secrets.
    for path in (
        "/api/arcades?province_code=310000000000&title_name=maimai",
        "/api/arcades/7",
        "/api/regions/provinces?country_code=CN",
    ):
        resp = client.get(path)
        assert resp.status_code == 503
        assert resp.headers.get("Retry-After") == "3"
        assert resp.headers.get("Cache-Control") == "no-store"
        body = resp.json()
        assert body["code"] == "arcade_store_timeout"
        assert body["retryable"] is True
        assert "secret-upstream" not in resp.text
        assert "secret-anon-key" not in resp.text

    # Upstream recovers -> warm cache returns 200.
    mode[0] = "ok"
    assert client.get("/api/arcades?province_code=310000000000&title_name=maimai").status_code == 200
    assert client.get("/api/arcades/7").status_code == 200
    assert client.get("/api/regions/provinces?country_code=CN").status_code == 200

    # Expire fresh TTL and trigger another timeout -> all three serve stale 200.
    now[0] += 61.0
    mode[0] = "timeout"
    listing_stale = client.get("/api/arcades?province_code=310000000000&title_name=maimai")
    detail_stale = client.get("/api/arcades/7")
    regions_stale = client.get("/api/regions/provinces?country_code=CN")
    assert listing_stale.status_code == 200
    assert listing_stale.json()["items"][0]["id"] == 7
    assert detail_stale.status_code == 200
    assert detail_stale.json()["id"] == 7
    assert regions_stale.status_code == 200
    assert regions_stale.json()[0]["code"] == "310000000000"
