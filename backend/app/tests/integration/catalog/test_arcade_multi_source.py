"""Multi-source arcade catalog: merge ETL, unified ids and HTTP routes.

Covers the BEMANICN + nearcade seed merge (``scripts/etl/merge_arcade_sources.py``),
the single integer identity in ``LocalArcadeStore`` and the
``/api/arcades/{shop_id}`` route. All data here is synthetic.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.agent.tools.base import ToolArgumentPreparationError
from app.agent.tools.spec import ToolContext
from app.domain.arcade.tools.db_query_tool import DBQueryTool
from app.domain.arcade.tools.executors import db_query, result_selection
from app.domain.arcade.replies import snapshot_shops
from app.infra.db.local.arcade_store import LocalArcadeStore
from app.infra.db.online import SupabaseArcadeRepository, SupabaseRepositoryConfig
from backend.app.tests.integration.support._api_test_support import _build_client_with_rows
from scripts.etl import merge_arcade_sources as merge

REGIONS = [
    {"id": "CN", "level": "country", "name": {"zh": "中国", "en": "China"}},
    {"id": "CN-31", "level": "province", "name": {"zh": "上海市", "en": "Shanghai"}},
    {"id": "CN-310106", "level": "county", "name": {"zh": "静安区", "en": "Jing'an"}},
    {"id": "CN-44", "level": "province", "name": {"zh": "广东省", "en": "Guangdong"}},
    {"id": "CN-4401", "level": "city", "name": {"zh": "广州市", "en": "Guangzhou"}},
    {"id": "CN-440106", "level": "county", "name": {"zh": "天河区", "en": "Tianhe"}},
    {"id": "CN-42", "level": "province", "name": {"zh": "湖北省", "en": "Hubei"}},
    {"id": "CN-4290", "level": "city", "name": {"zh": "省直辖县级行政区划", "en": "County-level"}},
    {"id": "CN-429004", "level": "county", "name": {"zh": "仙桃市", "en": "Xiantao"}},
    {"id": "CN-71", "level": "province", "name": {"zh": "台湾省", "en": "Taiwan"}},
    {"id": "CN-7101", "level": "city", "name": {"zh": "台北市", "en": "Taipei"}},
    {"id": "JP", "level": "country", "name": {"zh": "日本", "en": "Japan"}},
    {"id": "JP-13", "level": "province", "name": {"zh": "东京都", "en": "Tokyo"}},
    {"id": "JP:64500", "level": "city", "name": {"zh": "东京", "en": "Tokyo"}},
]


def _bemanicn(source_id: int, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "source": "bemanicn",
        "source_id": source_id,
        "source_url": f"https://map.bemanicn.com/s/{source_id}",
        "name": f"BEM {source_id}",
        "name_pinyin": f"bem-{source_id}",
        "address": "old address",
        "transport": "Metro line 2",
        "comment": "shop-level comment that must not be published",
        "province_code": "310000000000",
        "province_name": "上海市",
        "city_code": "310100000000",
        "city_name": "上海市",
        "county_code": "310106000000",
        "county_name": "静安区",
        "price": "1",
        "start_time": 10,
        "end_time": 22,
        "fav_count": 7,
        "status": 1,
        "image_thumb": {"url": "https://example.invalid/thumb.jpg"},
        "created_at": "2020-03-21T05:09:08.000000Z",
        "updated_at": "2026-02-16T02:18:21.000000Z",
        "arcades": [{"id": 1, "title_id": 1, "title_name": "maimai DX", "quantity": 2, "coin": 4}],
    }
    row.update(overrides)
    return row


def _nearcade(shop_id: int, region: list[str], coords: list[float], **overrides: object) -> dict[str, object]:
    shop: dict[str, object] = {
        "id": shop_id,
        "name": f"NC {shop_id}",
        "address": {"general": [], "detailed": "new address", "region": region},
        "openingHours": [[{"hour": 10, "minute": 0}, {"hour": 2, "minute": 0}]],
        "games": [
            {
                "gameId": shop_id * 1000,
                "titleId": 1,
                "name": "maimai DX",
                "version": "2026",
                "comment": "machine comment",
                "quantity": 9,
                "cost": "5币",
            }
        ],
        "location": {"type": "Point", "coordinates": coords},
        "createdAt": {"$date": "2020-03-21T05:09:08Z"},
        "updatedAt": {"$date": "2026-06-30T11:01:28Z"},
        "ownerId": "private-owner",
    }
    shop.update(overrides)
    return shop


@pytest.fixture()
def merged() -> tuple[list[dict[str, object]], merge.MergeStats]:
    regions = merge.RegionIndex(REGIONS)
    bemanicn = [_bemanicn(1), _bemanicn(2), _bemanicn(5)]
    nearcade = [
        # Verified pair: 10000 + id and identical createdAt.
        _nearcade(10001, ["CN", "CN-31", "CN-310106"], [121.455458, 31.22933]),
        # 10000 + id but a different createdAt: not the same shop.
        _nearcade(10005, ["CN", "CN-44", "CN-4401", "CN-440106"], [113.3, 23.1],
                  createdAt={"$date": "2024-01-01T00:00:00Z"}),
        # nearcade-only shops; their nearcade ids collide with BEMANICN ids,
        # but the merged catalog renumbers them into the reserved block.
        _nearcade(2, ["JP", "JP-13", "JP:64500"], [139.77, 35.69],
                  openingHours=[[{"hour": 10, "minute": 0}, {"hour": 21, "minute": 0}]] * 5
                  + [[{"hour": 9, "minute": 30}, {"hour": 23, "minute": 0}]] * 2),
        _nearcade(10848, ["CN", "CN-42", "CN-4290", "CN-429004"], [113.45, 30.36]),
        _nearcade(20001, ["CN", "CN-71", "CN-7101"], [121.5, 25.04]),
    ]
    return merge.build_runtime_rows(bemanicn, nearcade, regions)


def _row_by_id(rows: list[dict[str, object]], shop_id: int) -> dict[str, object]:
    return next(row for row in rows if row["id"] == shop_id)


def test_merge_pairs_only_verified_offset_ids(merged) -> None:
    rows, stats = merged

    assert stats.merged == 1
    assert stats.id_offset_candidates == 2
    assert stats.id_offset_rejected_created_at == 1
    assert stats.bemanicn_only == 2
    assert stats.nearcade_only == 4
    assert len({row["id"] for row in rows}) == len(rows) == 7
    assert 10000002 in {row["id"] for row in rows}

    pair = _row_by_id(rows, 1)
    assert pair["id"] == 1
    assert "sources" not in pair and "source_url" not in pair
    # nearcade wins for facts it maintains...
    assert pair["name"] == "NC 10001"
    assert pair["address"] == "new address"
    assert pair["arcades"][0]["quantity"] == 9
    assert pair["arcades"][0]["coin"] == "5币"
    assert pair["updated_at"] == "2026-06-30T11:01:28Z"
    # ...BEMANICN keeps the fields nearcade lacks and its admin codes.
    assert pair["name_pinyin"] == "bem-1"
    assert pair["transport"] == "Metro line 2"
    assert pair["price"] == "1"
    assert pair["county_code"] == "310106000000"
    assert pair["created_at"] == "2020-03-21T05:09:08Z"
    # China stores GCJ-02 as-is: no datum conversion.
    assert (pair["longitude_gcj02"], pair["latitude_gcj02"]) == (121.455458, 31.22933)
    assert pair["coord_system"] == "gcj02"
    assert pair["start_time"] == 10 and pair["end_time"] == 26
    assert pair["opening_hours"][0] == {"day": "mon", "open": "10:00", "close": "+1 02:00"}

    rejected = _row_by_id(rows, 5)
    assert rejected["name"] == "BEM 5"
    assert "sources" not in rejected and "source_url" not in rejected
    assert _row_by_id(rows, 10010005)["city_name"] == "广州市"


def test_merge_maps_regions_and_datums(merged) -> None:
    rows, _ = merged

    tokyo = _row_by_id(rows, 10000002)
    assert tokyo["country_code"] == "JP"
    assert (tokyo["province_code"], tokyo["province_name"]) == ("JP-13", "东京都")
    assert tokyo["coord_system"] == "wgs84"
    # Outside mainland China GCJ-02 equals WGS-84; both are filled.
    assert tokyo["longitude_wgs84"] == tokyo["longitude_gcj02"] == 139.77
    # A varying weekly schedule has no single start/end projection.
    assert tokyo["start_time"] is None and tokyo["end_time"] is None
    assert tokyo["opening_hours"][5] == {"day": "sat", "open": "09:30", "close": "23:00"}

    xiantao = _row_by_id(rows, 10010848)
    assert (xiantao["city_code"], xiantao["city_name"]) == ("429004000000", "仙桃市")

    taipei = _row_by_id(rows, 10020001)
    assert taipei["coord_system"] == "wgs84"
    assert taipei["province_code"] == "710000000000"


def test_coordinate_system_follows_declared_value_first() -> None:
    assert merge.coordinate_system_for(["CN", "CN-31"]) == "gcj02"
    assert merge.coordinate_system_for(["CN", "CN-71", "CN-7101"]) == "wgs84"
    assert merge.coordinate_system_for(["JP"]) == "wgs84"
    assert merge.coordinate_system_for(["JP"], "GCJ02") == "gcj02"


def test_opening_hours_canonicalization() -> None:
    full_day = merge.canonical_opening_hours([[{"hour": 0, "minute": 0}, {"hour": 0, "minute": 0}]])
    assert full_day is not None and full_day[0] == {"day": "mon", "open": "00:00", "close": "+1 00:00"}
    assert merge.hours_projection(full_day) == (0, 24)
    assert merge.canonical_opening_hours([[{"hour": 10, "minute": 0}]]) is None
    assert merge.canonical_opening_hours([]) is None


def test_dataset_rows_are_redacted(merged) -> None:
    rows, _ = merged
    published = [merge.dataset_row(row) for row in rows]
    text = json.dumps(published, ensure_ascii=False)

    for forbidden in ("shop-level comment", "private-owner", "thumb.jpg", "fav_count", '"raw"', "status"):
        assert forbidden not in text
    pair = _row_by_id(published, 1)
    assert set(pair) == set(merge._DATASET_SHOP_FIELDS)
    assert "source_id" not in pair and "shop_key" not in pair and "sources" not in pair
    assert pair["arcades"] == [
        {"title_id": 1, "title_name": "maimai DX", "quantity": 9, "version": "2026", "coin": "5币",
         "comment": "machine comment"}
    ]
    assert (pair["longitude"], pair["latitude"], pair["coord_system"]) == (121.455458, 31.22933, "gcj02")
    tokyo = _row_by_id(published, 10000002)
    assert (tokyo["longitude"], tokyo["coord_system"]) == (139.77, "wgs84")


def test_cli_writes_runtime_dataset_and_manifest(tmp_path: Path) -> None:
    bemanicn = tmp_path / "bemanicn.jsonl"
    bemanicn.write_text(json.dumps(_bemanicn(1)) + "\n", encoding="utf-8")
    shops = tmp_path / "shops.json"
    shops.write_text(json.dumps([_nearcade(10001, ["CN", "CN-31", "CN-310106"], [121.4, 31.2])]), encoding="utf-8")
    regions = tmp_path / "regions.json"
    regions.write_text(json.dumps(REGIONS), encoding="utf-8")

    code = merge.main([
        "--bemanicn", str(bemanicn),
        "--nearcade-shops", str(shops),
        "--nearcade-regions", str(regions),
        "--seed-commit", "fcbfd555c7b81c3d10a1ccc2460836ea55a9a90a",
        "--runtime-output", str(tmp_path / "runtime.jsonl"),
        "--dataset-dir", str(tmp_path / "dataset"),
    ])

    assert code == 0
    manifest = json.loads((tmp_path / "dataset" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["license"] == "MPL-2.0"
    assert manifest["counts"]["merged"] == 1
    assert manifest["files"]["arcades.jsonl"]["rows"] == 1
    assert manifest["sources"][0]["seed_commit"] == "fcbfd555c7b81c3d10a1ccc2460836ea55a9a90a"
    assert manifest["id_scheme"]["nearcade_only"] == "10000000 + nearcade_id"
    store = LocalArcadeStore.from_jsonl(tmp_path / "runtime.jsonl")
    assert "sources" not in store.get_shop(1)
    assert "source_url" not in store.get_shop(1)


def test_cli_rejects_non_hash_seed_commit(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        merge.parse_args([
            "--bemanicn", "a", "--nearcade-shops", "b", "--nearcade-regions", "c",
            "--seed-commit", "main", "--dataset-dir", str(tmp_path),
        ])


def test_store_resolves_unified_ids(tmp_path: Path, merged) -> None:
    rows, _ = merged
    path = tmp_path / "rows.jsonl"
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    store = LocalArcadeStore.from_jsonl(path)

    assert store.get_shop(2)["name"] == "BEM 2"
    assert store.get_shop(10000002)["name"] == "NC 2"
    assert store.get_shop(10010005)["name"] == "NC 10005"
    assert store.get_shop(99999999) is None

    # Region path names are searchable (English names for overseas shops).
    items, total = store.list_shops(
        keyword="tokyo", province_code=None, city_code=None, county_code=None,
        has_arcades=None, page=1, page_size=10,
    )
    assert total == 1 and items[0]["id"] == 10000002


def test_store_rejects_duplicate_id_in_constructor() -> None:
    row = {"id": 1, "source": "bemanicn", "name": "A"}
    with pytest.raises(ValueError):
        LocalArcadeStore([row, dict(row)], stats=None)  # type: ignore[arg-type]


def test_detail_route_uses_unified_id(tmp_path: Path, merged) -> None:
    rows, _ = merged
    client = _build_client_with_rows(tmp_path, rows)

    tokyo = client.get("/api/arcades/10000002")
    assert tokyo.status_code == 200
    body = tokyo.json()
    assert body["id"] == 10000002
    assert body["country_code"] == "JP"
    assert body["opening_hours"][0] == {"day": "mon", "open": "10:00", "close": "21:00"}
    assert body["geo"]["wgs84"]["lng"] == 139.77

    merged_detail = client.get("/api/arcades/1").json()
    assert merged_detail["id"] == 1
    assert "sources" not in merged_detail and "source_url" not in merged_detail

    assert client.get("/api/arcades/999").status_code == 404
    assert client.get("/api/arcades/not-an-int").status_code == 422
    assert client.get("/api/arcades/bemanicn/1").status_code == 404

    listing = client.get("/api/arcades", params={"keyword": "NC 2", "page_size": 5}).json()
    ids = [item["id"] for item in listing["items"]]
    assert 10000002 in ids


def _store_from(tmp_path: Path, rows: list[dict[str, object]]) -> LocalArcadeStore:
    path = tmp_path / "tool_rows.jsonl"
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return LocalArcadeStore.from_jsonl(path)


def test_db_query_uses_unified_shop_id(tmp_path: Path, merged) -> None:
    rows, _ = merged
    tool = DBQueryTool(_store_from(tmp_path, rows))
    context = ToolContext(lambda name: tool if name == "db_query_tool" else None)

    bem = db_query.execute(context, {"shop_id": 2, "page": 1, "page_size": 5})
    assert bem.output["shop"]["id"] == 2
    candidates = next(item for item in bem.artifacts if item.key == "search_candidates")
    assert candidates.append_key == "id"

    nc = db_query.execute(context, {"shop_id": 10000002, "page": 1, "page_size": 5})
    assert nc.output["shop"]["id"] == 10000002
    assert nc.output["shop"]["source"] == "nearcade"

    missing = db_query.execute(context, {"shop_id": 999, "page": 1, "page_size": 5})
    assert missing.output["shop"] is None


def test_db_query_country_code_filters_overseas(tmp_path: Path, merged) -> None:
    rows, _ = merged
    tool = DBQueryTool(_store_from(tmp_path, rows))
    context = ToolContext(lambda name: tool if name == "db_query_tool" else None)

    result = db_query.execute(context, {"country_code": "jp", "page": 1, "page_size": 10})

    assert result.output["total"] == 1
    assert [row["id"] for row in result.output["shops"]] == [10000002]
    assert result.output["query"]["country_code"] == "JP"


def test_db_query_schema_exposes_country_code() -> None:
    schema_path = (
        Path(__file__).resolve().parents[3]
        / "domain/arcade/tools/schemas/db_query_tool.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    country = schema["input_schema"]["properties"]["country_code"]

    assert country["default"] is None
    assert country["anyOf"] == [{"type": "string"}, {"type": "null"}]


def test_result_selection_uses_unified_ids() -> None:
    bem = {"id": 2, "source": "bemanicn", "name": "A"}
    nc = {"id": 10000002, "source": "nearcade", "name": "B"}
    other = {"id": 7, "source": "bemanicn", "name": "C"}

    args, _ = result_selection.prepare_arguments(
        {"selected_shop_ids": [7, 10000002]}, {"search_candidates": [nc, other]}
    )
    assert args["selected_shops"] == [other, nc]

    with pytest.raises(ToolArgumentPreparationError, match="not current-turn candidates"):
        result_selection.prepare_arguments({"selected_shop_ids": [999]}, {"search_candidates": [bem, nc]})

    # The same shop appearing twice (e.g. paging overlap) keeps the first row.
    args, _ = result_selection.prepare_arguments(
        {"selected_shop_ids": [10000002]}, {"search_candidates": [nc, dict(nc)]}
    )
    assert args["selected_shops"] == [nc]


def test_display_projection_keeps_distinct_ids() -> None:
    bem = {"id": 2, "source": "bemanicn", "name": "A"}
    nc = {"id": 10000002, "source": "nearcade", "name": "B"}

    assert snapshot_shops({"shops": [bem], "shop": nc}) == [bem, nc]
    assert snapshot_shops({"shops": [bem], "shop": dict(bem)}) == [bem]


def test_fractional_hours_are_served(tmp_path: Path) -> None:
    """Half-hour schedules project to fractional hours (23:30 -> 23.5)."""
    regions = merge.RegionIndex(REGIONS)
    shop = _nearcade(
        12,
        ["JP", "JP-13", "JP:64500"],
        [139.7, 35.6],
        openingHours=[[{"hour": 10, "minute": 0}, {"hour": 23, "minute": 30}]],
    )
    rows, _ = merge.build_runtime_rows([], [shop], regions)
    assert (rows[0]["start_time"], rows[0]["end_time"]) == (10, 23.5)
    client = _build_client_with_rows(tmp_path, rows)

    detail = client.get("/api/arcades/10000012")
    assert detail.status_code == 200
    assert detail.json()["end_time"] == 23.5
    listing = client.get("/api/arcades", params={"keyword": "NC 12"})
    assert listing.status_code == 200
    assert listing.json()["items"][0]["end_time"] == 23.5


def test_region_cascade_supports_global_countries_and_default_cn(tmp_path: Path, merged) -> None:
    rows, _ = merged
    store = _store_from(tmp_path, rows)

    countries = store.list_countries()
    assert [(item["code"], item["name"], item["count"]) for item in countries] == [
        ("CN", "中国", 6),
        ("JP", "日本", 1),
    ]

    # Omitting country_code preserves default CN province list.
    cn_provinces = {item["code"] for item in store.list_provinces()}
    assert cn_provinces == {"310000000000", "440000000000", "420000000000", "710000000000"}

    # Explicit country_code returns overseas first-level regions and cities.
    jp_provinces = store.list_provinces(country_code="JP")
    assert jp_provinces == [{"code": "JP-13", "name": "东京都", "count": 1}]
    assert store.list_cities("JP-13") == [{"code": "JP:64500", "name": "东京", "count": 1}]
    assert store.list_cities(country_code="JP") == [{"code": "JP:64500", "name": "东京", "count": 1}]
    assert store.list_counties("JP:64500") == []

    # Filtering by country_code scopes results cleanly.
    jp_shops, jp_total = store.list_shops(
        keyword=None, country_code="JP", province_code=None, city_code=None, county_code=None,
        has_arcades=None, page=1, page_size=5,
    )
    assert jp_total == 1 and jp_shops[0]["id"] == 10000002

    # HTTP region & arcade endpoints expose countries, overseas provinces/cities, and country filtering.
    client = _build_client_with_rows(tmp_path, rows)
    countries_resp = client.get("/api/regions/countries")
    assert countries_resp.status_code == 200
    assert countries_resp.json()[0]["code"] == "CN"
    assert countries_resp.json()[1] == {"code": "JP", "name": "日本", "name_en": "Japan", "count": 1}

    jp_prov_resp = client.get("/api/regions/provinces", params={"country_code": "JP"})
    assert jp_prov_resp.status_code == 200
    assert jp_prov_resp.json() == [{"code": "JP-13", "name": "东京都", "count": 1}]

    jp_cities_resp = client.get("/api/regions/cities", params={"country_code": "JP"})
    assert jp_cities_resp.status_code == 200
    assert jp_cities_resp.json() == [{"code": "JP:64500", "name": "东京", "count": 1}]

    missing_city_param = client.get("/api/regions/cities")
    assert missing_city_param.status_code == 422

    jp_arcades_resp = client.get("/api/arcades", params={"country_code": "JP"})
    assert jp_arcades_resp.status_code == 200
    assert jp_arcades_resp.json()["total"] == 1
    assert jp_arcades_resp.json()["items"][0]["id"] == 10000002


def test_supabase_repository_preserves_country_filter_semantics() -> None:
    calls: list[tuple[str, dict]] = []

    def legacy_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append((request.url.path, payload))
        if request.url.path.endswith("/arcadegent_list_regions") and payload["p_level"] == "country":
            return httpx.Response(400, text="invalid_region_level:country")
        if request.url.path.endswith("/arcadegent_search_shops"):
            if "p_country_code" in payload or "p_shop_name" in payload or "p_title_name" in payload:
                return httpx.Response(
                    404,
                    text='{"code":"PGRST202","message":"Could not find the function public.arcadegent_search_shops"}',
                )
            return httpx.Response(200, json={"rows": [], "total": 0})
        raise AssertionError(f"unexpected path {request.url.path}")

    repo = SupabaseArcadeRepository(
        SupabaseRepositoryConfig(url="https://example.supabase.co", key="anon-key", timeout_seconds=3),
        client=httpx.Client(transport=httpx.MockTransport(legacy_handler)),
    )

    assert repo.list_countries() == [{"code": "CN", "name": "中国", "name_en": "China", "count": 0}]

    # Without country_code, missing p_shop_name/p_title_name safely folds into p_keyword.
    rows, total = repo.list_shops(
        keyword=None,
        shop_name="Arcade",
        title_name="maimai",
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=1,
        page_size=10,
    )
    assert rows == [] and total == 0
    assert calls[-1][1]["p_keyword"] == "Arcade maimai"

    # With country_code, legacy RPC must fail explicitly rather than silently returning global rows.
    count_before = len(calls)
    with pytest.raises(RuntimeError, match="supabase_rpc_country_filter_unsupported"):
        repo.list_shops(
            keyword=None,
            country_code="JP",
            province_code=None,
            city_code=None,
            county_code=None,
            has_arcades=None,
            page=1,
            page_size=10,
        )
    assert len(calls) == count_before + 1

    # Server 500 errors must never trigger any fallback retry.
    error_calls = 0

    def server_error_handler(request: httpx.Request) -> httpx.Response:
        nonlocal error_calls
        error_calls += 1
        return httpx.Response(500, text="boom")

    failing_repo = SupabaseArcadeRepository(
        SupabaseRepositoryConfig(url="https://example.supabase.co", key="anon-key", timeout_seconds=3),
        client=httpx.Client(transport=httpx.MockTransport(server_error_handler)),
    )
    with pytest.raises(RuntimeError, match="supabase_rpc_failed:arcadegent_search_shops:500"):
        failing_repo.list_shops(
            keyword=None,
            country_code="CN",
            province_code=None,
            city_code=None,
            county_code=None,
            has_arcades=None,
            page=1,
            page_size=10,
        )
    assert error_calls == 1
    with pytest.raises(RuntimeError, match="supabase_rpc_failed:arcadegent_list_regions:500"):
        failing_repo.list_countries()
    assert error_calls == 2
