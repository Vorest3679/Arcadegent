"""Unit tests for Phase 2: SSE global limit, client-aware rate limits, and async Supabase repos."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import threading

import httpx
import pytest

from app.infra.db.errors import ArcadeRepositoryUnavailableError
from app.infra.db.online.arcade_repository import SupabaseArcadeRepository
from app.infra.db.online.config import SupabaseRepositoryConfig
from app.infra.db.online.session_repository import SupabaseSessionStateRepository
from app.services.security.rate_limit import SSEConnectionGuard, SSEConnectionLimitExceeded


def test_sse_connection_guard_enforces_global_max_total() -> None:
    guard = SSEConnectionGuard(max_per_client=4, max_per_ip=8, max_total=2)
    guard.acquire(client_id="c1", source_ip="10.0.0.1")
    guard.acquire(client_id="c2", source_ip="10.0.0.2")
    with pytest.raises(SSEConnectionLimitExceeded):
        guard.acquire(client_id="c3", source_ip="10.0.0.3")

    guard.release(client_id="c1", source_ip="10.0.0.1")
    guard.acquire(client_id="c3", source_ip="10.0.0.3")


def test_supabase_arcade_repo_async_search_and_detail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/rpc/arcadegent_search_shops"):
            return httpx.Response(200, json={"rows": [{"source_id": 42, "source": "bemanicn", "name": "Test"}], "total": 1})
        if request.url.path.endswith("/rpc/arcadegent_get_shop"):
            return httpx.Response(200, json={"source_id": 42, "source": "bemanicn", "name": "Test"})
        return httpx.Response(404)

    repo = SupabaseArcadeRepository(
        SupabaseRepositoryConfig(url="https://example.supabase.co", key="test-key")
    )
    repo._async_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def run() -> None:
        repo._async_client_loop = asyncio.get_running_loop()
        rows, total = await repo.alist_shops(
            keyword=None,
            province_code=None,
            city_code=None,
            county_code=None,
            has_arcades=None,
            page=1,
            page_size=20,
        )
        assert total == 1
        assert rows[0]["id"] == 42
        detail = await repo.aget_shop(42)
        assert detail is not None and detail["id"] == 42
        await repo.aclose()

    asyncio.run(run())


def test_supabase_session_repo_async_rpc_and_fallback() -> None:
    calls: list[str] = []
    sample_row = {
        "session_id": "s1",
        "client_id": "c1",
        "intent": "search",
        "status": "completed",
        "title": "Test",
        "preview": "Hi",
        "visible_turn_count": 1,
        "artifact_shops": [],
        "created_at": "2026-12-23T00:00:00Z",
        "updated_at": "2026-12-23T00:00:00Z",
        "pinned_at": "2026-12-23T01:00:00Z",
    }

    def rpc_handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/rpc/arcadegent_list_session_summaries"):
            return httpx.Response(200, json=[sample_row])
        if request.url.path.endswith("/rpc/arcadegent_set_session_pinned"):
            body = json.loads(request.content)
            return httpx.Response(200, json=[{**sample_row, "pinned_at": "2026-12-23T02:00:00Z" if body["p_pinned"] else None}])
        if request.url.path.endswith("/chat_sessions"):
            return httpx.Response(200, json=[{"session_id": "s1", "client_id": "c1"}])
        return httpx.Response(404)

    repo = SupabaseSessionStateRepository(
        SupabaseRepositoryConfig(url="https://example.supabase.co", key="test-key")
    )
    repo._async_client = httpx.AsyncClient(transport=httpx.MockTransport(rpc_handler))

    async def run() -> None:
        repo._async_client_loop = asyncio.get_running_loop()
        summaries = await repo.alist_session_summaries(limit=20, client_id="c1")
        assert len(summaries) == 1
        assert summaries[0].pinned_at == "2026-12-23T01:00:00Z"

        pinned = await repo.aset_session_pinned("s1", pinned=True, client_id="c1")
        assert pinned is not None and pinned.pinned_at == "2026-12-23T02:00:00Z"

        assert await repo.averify_session_owner("s1", client_id="c1") is True
        assert await repo.averify_session_owner("s1", client_id="other") is False
        await repo.aclose()

    asyncio.run(run())
    assert calls.count("/rest/v1/rpc/arcadegent_list_session_summaries") == 1
    assert calls.count("/rest/v1/rpc/arcadegent_set_session_pinned") == 1


def test_amap_pacer_spaces_slots_and_enforces_bounded_wait() -> None:
    from app.services.geo.amap_pacer import AMapQueueFullError, AMapRequestPacer, is_amap_qps_error

    now = [100.0]
    sleeps: list[float] = []

    def fake_clock() -> float:
        return now[0]

    def fake_sleep(dt: float) -> None:
        sleeps.append(dt)

    pacer = AMapRequestPacer(
        max_qps=2.0,  # 0.5s per slot
        max_queue_size=4,
        max_wait_seconds=1.1,
        clock=fake_clock,
        sleep_sync=fake_sleep,
    )
    pacer.acquire_sync()  # slot @ 100.0 -> wait 0.0, next=100.5
    pacer.acquire_sync()  # slot @ 100.5 -> wait 0.5, next=101.0
    pacer.acquire_sync()  # slot @ 101.0 -> wait 1.0, next=101.5
    with pytest.raises(AMapQueueFullError):
        pacer.acquire_sync()  # slot @ 101.5 -> wait 1.5 > 1.1 -> fail fast

    assert sleeps == [pytest.approx(0.5), pytest.approx(1.0)]
    assert is_amap_qps_error({"status": "0", "infocode": "10021"}) is True
    assert is_amap_qps_error({"status": "0", "infocode": "10004"}) is True
    assert is_amap_qps_error({"status": "1", "infocode": "10000"}) is False


def test_amap_route_provider_retries_on_10021_via_pacer(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domain.arcade.tools.route_providers import AMapConfig, AMapRouteProvider
    from app.protocol.messages import Location
    from app.services.geo.amap_pacer import AMapRequestPacer

    attempts = {"count": 0}
    penalties: list[float] = []

    class _FakeResponse:
        def __init__(self, payload: dict) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url: str) -> _FakeResponse:
            attempts["count"] += 1
            if attempts["count"] == 1:
                return _FakeResponse({"status": "0", "infocode": "10021", "info": "CUQPS_HAS_EXCEEDED_THE_LIMIT"})
            return _FakeResponse(
                {
                    "status": "1",
                    "infocode": "10000",
                    "route": {
                        "paths": [
                            {"distance": "850", "duration": "600", "steps": [{"polyline": "121.4,31.2;121.41,31.21"}]}
                        ]
                    },
                }
            )

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)
    pacer = AMapRequestPacer(max_qps=0.0, max_qps_retries=2)
    orig_penalize = pacer.penalize

    def spy_penalize(extra_seconds: float = 0.5) -> None:
        penalties.append(extra_seconds)
        orig_penalize(extra_seconds)

    pacer.penalize = spy_penalize  # type: ignore[method-assign]
    provider = AMapRouteProvider(
        AMapConfig(api_key="test-key", base_url="https://restapi.amap.com", timeout_seconds=5.0),
        pacer=pacer,
    )

    route = asyncio.run(
        provider.plan_route(
            mode="walking",
            origin=Location(lng=121.4, lat=31.2),
            destination=Location(lng=121.41, lat=31.21),
        )
    )
    assert attempts["count"] == 2
    assert len(penalties) == 1
    assert route.distance_m == 850
    assert route.duration_s == 600


def test_supabase_session_repo_rpc_error_propagates_and_sync_uses_rpc() -> None:
    calls: list[str] = []
    sample_row = {
        "session_id": "s1",
        "client_id": "c1",
        "intent": "search",
        "status": "completed",
        "title": "Test",
        "preview": "Hi",
        "visible_turn_count": 1,
        "artifact_shops": [],
        "created_at": "2026-12-23T00:00:00Z",
        "updated_at": "2026-12-23T00:00:00Z",
        "pinned_at": "2026-12-23T03:00:00Z",
    }

    # 1) RPC HTTP error propagates cleanly without silent downgrade.
    def error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="<html>Not Found</html>")

    repo_err = SupabaseSessionStateRepository(
        SupabaseRepositoryConfig(url="https://example.supabase.co", key="test-key")
    )
    repo_err._async_client = httpx.AsyncClient(transport=httpx.MockTransport(error_handler))

    async def run_err() -> None:
        repo_err._async_client_loop = asyncio.get_running_loop()
        with pytest.raises(RuntimeError, match="supabase_session_request_failed"):
            await repo_err.alist_session_summaries(limit=10, client_id="c1")
        await repo_err.aclose()

    asyncio.run(run_err())

    # 2) Sync protocol methods also use 1-RTT RPCs directly.
    def sync_rpc_handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/rpc/arcadegent_list_session_summaries"):
            return httpx.Response(200, json=[sample_row])
        if request.url.path.endswith("/rpc/arcadegent_set_session_pinned"):
            return httpx.Response(200, json=[{**sample_row, "pinned_at": None}])
        return httpx.Response(404)

    repo_sync = SupabaseSessionStateRepository(
        SupabaseRepositoryConfig(url="https://example.supabase.co", key="test-key"),
        client=httpx.Client(transport=httpx.MockTransport(sync_rpc_handler)),
    )
    rows = repo_sync.list_session_summaries(limit=10, client_id="c1")
    assert len(rows) == 1 and rows[0].pinned_at == "2026-12-23T03:00:00Z"
    unpinned = repo_sync.set_session_pinned("s1", pinned=False, client_id="c1")
    assert unpinned is not None and unpinned.pinned_at is None
    assert calls == [
        "/rest/v1/rpc/arcadegent_list_session_summaries",
        "/rest/v1/rpc/arcadegent_set_session_pinned",
    ]


def test_amap_pacer_async_concurrent_queue_saturation() -> None:
    from app.services.geo.amap_pacer import AMapQueueFullError, AMapRequestPacer

    async def run() -> None:
        pacer = AMapRequestPacer(max_qps=10.0, max_queue_size=2, max_wait_seconds=5.0)
        # 1st acquires immediately, 2nd & 3rd queue up (queued=2), 4th fails fast with AMapQueueFullError.
        results = await asyncio.gather(
            pacer.acquire_async(),
            pacer.acquire_async(),
            pacer.acquire_async(),
            pacer.acquire_async(),
            return_exceptions=True,
        )
        errors = [r for r in results if isinstance(r, AMapQueueFullError)]
        assert len(errors) == 1
        assert pacer.stats()["queued"] == 0

    asyncio.run(run())


def test_sliding_window_rate_limiter_limit_override_caps_cookie_rotation() -> None:
    from app.services.security.rate_limit import RateLimitExceeded, SlidingWindowRateLimiter

    limiter = SlidingWindowRateLimiter(limit=2, window_seconds=60.0)
    # 5 distinct clients from one NAT IP each get 2 requests (total 10 == 2 * 5).
    for idx in range(5):
        for _ in range(2):
            limiter.acquire(f"client:c{idx}")
            limiter.acquire("ip_shared:1.2.3.4", limit_override=limiter.limit * 5)

    # 6th rotated client from the same IP hits the shared IP ceiling.
    limiter.acquire("client:c5")
    with pytest.raises(RateLimitExceeded):
        limiter.acquire("ip_shared:1.2.3.4", limit_override=limiter.limit * 5)


def test_supabase_repository_caches_hot_shop_list_and_detail_with_isolation() -> None:
    calls: list[tuple[str, dict]] = []
    now = [100.0]

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append((request.url.path, payload))
        if request.url.path.endswith("/arcadegent_search_shops"):
            return httpx.Response(
                200,
                json={
                    "rows": [{"source_id": 7, "name": "烈火", "arcades": [{"title_name": "maimai", "quantity": 6}]}],
                    "total": 1,
                },
            )
        if request.url.path.endswith("/arcadegent_get_shop"):
            if payload["p_source_id"] == 7:
                return httpx.Response(200, json={"source_id": 7, "name": "烈火"})
            return httpx.Response(200, json=None)
        raise AssertionError(f"unexpected path {request.url.path}")

    repo = SupabaseArcadeRepository(
        SupabaseRepositoryConfig(
            url="https://example.supabase.co",
            key="anon-key",
            shop_list_cache_ttl_seconds=60.0,
            shop_detail_cache_ttl_seconds=60.0,
        ),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=lambda: now[0],
    )

    rows_1, total_1 = repo.list_shops(
        keyword=None,
        country_code="cn",
        province_code="310000000000",
        city_code=None,
        county_code=None,
        title_name="maimai",
        has_arcades=True,
        page=1,
        page_size=20,
    )
    rows_1[0]["name"] = "mutated"
    rows_2, total_2 = repo.list_shops(
        keyword=" ",
        country_code="CN",
        province_code="310000000000",
        city_code=None,
        county_code=None,
        title_name="maimai",
        has_arcades=True,
        page=1,
        page_size=20,
    )
    assert total_1 == total_2 == 1
    assert rows_2[0]["name"] == "烈火"
    assert len(calls) == 1

    detail_1 = repo.get_shop(7)
    assert detail_1 is not None
    detail_1["name"] = "mutated-detail"
    detail_2 = repo.get_shop(7)
    assert detail_2 == {"id": 7, "name": "烈火"}
    assert len(calls) == 2

    # Missing shop results (None) are not cached to avoid 404 cache pollution.
    assert repo.get_shop(999) is None
    assert repo.get_shop(999) is None
    assert len(calls) == 4

    now[0] += 61.0
    assert repo.get_shop(7) == {"id": 7, "name": "烈火"}
    assert len(calls) == 5


def test_supabase_repository_bounds_cache_and_isolates_distance_queries() -> None:
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload)
        return httpx.Response(200, json={"rows": [{"source_id": 1, "name": "Shop"}], "total": 1})

    repo = SupabaseArcadeRepository(
        SupabaseRepositoryConfig(
            url="https://example.supabase.co",
            key="anon-key",
            shop_list_cache_max_entries=2,
            shop_distance_cache_max_entries=1,
        ),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    def query(keyword: str | None = None, lng: float | None = None, lat: float | None = None) -> None:
        repo.list_shops(
            keyword=keyword,
            province_code=None,
            city_code=None,
            county_code=None,
            has_arcades=None,
            page=1,
            page_size=20,
            sort_by="distance" if lng is not None else "default",
            origin_lng=lng,
            origin_lat=lat,
            origin_coord_system="wgs84",
        )

    query(keyword="shanghai")
    query(keyword="maimai")
    assert len(calls) == 2

    # High-cardinality GPS distance queries must not evict hot non-distance entries.
    for idx in range(4):
        query(lng=121.47 + idx * 0.001, lat=31.23)
    assert len(calls) == 6

    query(keyword="shanghai")
    query(keyword="maimai")
    assert len(calls) == 6

    # Adding a 3rd non-distance key evicts the LRU entry ("shanghai").
    query(keyword="beijing")
    assert len(calls) == 7
    query(keyword="maimai")
    assert len(calls) == 7
    query(keyword="shanghai")
    assert len(calls) == 8


def test_supabase_repository_coalesces_concurrent_sync_region_loads() -> None:
    entered = threading.Event()
    release = threading.Event()
    rpc_count = 0
    count_lock = threading.Lock()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal rpc_count
        with count_lock:
            rpc_count += 1
        entered.set()
        assert release.wait(timeout=5.0)
        return httpx.Response(
            200,
            json=[{"code": "310000000000", "name": "上海市", "count": 210}],
        )

    repo = SupabaseArcadeRepository(
        SupabaseRepositoryConfig(url="https://example.supabase.co", key="anon-key"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    worker_count = 20
    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        futures = [pool.submit(repo.list_provinces, "CN") for _ in range(worker_count)]
        assert entered.wait(timeout=5.0)
        deadline = threading.Event()
        while repo.cache_stats()["regions"]["coalesced"] < worker_count - 1:
            deadline.wait(0.005)
        release.set()
        results = [fut.result(timeout=5.0) for fut in futures]

    assert rpc_count == 1
    assert len(results) == worker_count
    assert all(rows == [{"code": "310000000000", "name": "上海市", "count": 210}] for rows in results)
    results[0][0]["name"] = "mutated"
    assert results[1][0]["name"] == "上海市"
    assert repo.cache_stats()["regions"]["coalesced"] == worker_count - 1


def test_supabase_repository_coalesces_async_loads_and_survives_waiter_cancel() -> None:
    async def scenario() -> None:
        region_started = asyncio.Event()
        release = asyncio.Event()
        rpc_counts = {"regions": 0, "list": 0, "detail": 0}

        async def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/arcadegent_list_regions"):
                rpc_counts["regions"] += 1
                region_started.set()
                await release.wait()
                return httpx.Response(200, json=[{"code": "310000000000", "name": "上海市", "count": 210}])
            if request.url.path.endswith("/arcadegent_search_shops"):
                rpc_counts["list"] += 1
                await release.wait()
                return httpx.Response(200, json={"rows": [{"source_id": 7, "name": "烈火"}], "total": 1})
            if request.url.path.endswith("/arcadegent_get_shop"):
                rpc_counts["detail"] += 1
                await release.wait()
                return httpx.Response(200, json={"source_id": 7, "name": "烈火"})
            raise AssertionError(f"unexpected path {request.url.path}")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as async_client:
            repo = SupabaseArcadeRepository(
                SupabaseRepositoryConfig(url="https://example.supabase.co", key="anon-key"),
                async_client=async_client,
            )
            region_tasks = [asyncio.create_task(repo.alist_provinces("CN")) for _ in range(25)]
            list_tasks = [
                asyncio.create_task(
                    repo.alist_shops(
                        keyword=None,
                        province_code="310000000000",
                        city_code=None,
                        county_code=None,
                        has_arcades=True,
                        page=1,
                        page_size=20,
                    )
                )
                for _ in range(15)
            ]
            detail_tasks = [asyncio.create_task(repo.aget_shop(7)) for _ in range(15)]

            await asyncio.wait_for(region_started.wait(), timeout=5.0)
            region_tasks[0].cancel()
            with pytest.raises(asyncio.CancelledError):
                await region_tasks[0]

            release.set()
            region_results = await asyncio.gather(*region_tasks[1:])
            list_results = await asyncio.gather(*list_tasks)
            detail_results = await asyncio.gather(*detail_tasks)
            await repo.aclose()

        assert rpc_counts == {"regions": 1, "list": 1, "detail": 1}
        assert all(item == [{"code": "310000000000", "name": "上海市", "count": 210}] for item in region_results)
        assert all(total == 1 and rows[0]["id"] == 7 for rows, total in list_results)
        assert all(item == {"id": 7, "name": "烈火"} for item in detail_results)

    asyncio.run(scenario())


def test_supabase_repository_falls_back_to_stale_cache_with_cooldown_and_recovers() -> None:
    now = [100.0]
    mode = ["ok_v1"]
    rpc_calls = {"regions": 0, "list": 0, "detail": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/arcadegent_list_regions"):
            rpc_calls["regions"] += 1
        elif request.url.path.endswith("/arcadegent_search_shops"):
            rpc_calls["list"] += 1
        elif request.url.path.endswith("/arcadegent_get_shop"):
            rpc_calls["detail"] += 1

        if mode[0] == "timeout":
            raise httpx.ReadTimeout("upstream timed out", request=request)
        if mode[0] == "503":
            return httpx.Response(503, text="upstream overloaded")

        suffix = "v1" if mode[0] == "ok_v1" else "v2"
        if request.url.path.endswith("/arcadegent_list_regions"):
            return httpx.Response(200, json=[{"code": "310000000000", "name": f"上海市-{suffix}"}])
        if request.url.path.endswith("/arcadegent_search_shops"):
            return httpx.Response(200, json={"rows": [{"source_id": 7, "name": f"烈火-{suffix}"}], "total": 1})
        return httpx.Response(200, json={"source_id": 7, "name": f"烈火-{suffix}"})

    repo = SupabaseArcadeRepository(
        SupabaseRepositoryConfig(
            url="https://example.supabase.co",
            key="anon-key",
            region_cache_ttl_seconds=60.0,
            region_cache_stale_seconds=300.0,
            shop_list_cache_ttl_seconds=60.0,
            shop_detail_cache_ttl_seconds=60.0,
            shop_cache_stale_seconds=300.0,
            stale_retry_interval_seconds=15.0,
        ),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=lambda: now[0],
    )

    assert repo.list_provinces("CN")[0]["name"] == "上海市-v1"
    rows, _ = repo.list_shops(
        keyword=None,
        province_code="310000000000",
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=1,
        page_size=20,
    )
    assert rows[0]["name"] == "烈火-v1"
    assert repo.get_shop(7) == {"id": 7, "name": "烈火-v1"}
    assert rpc_calls == {"regions": 1, "list": 1, "detail": 1}

    now[0] += 61.0
    mode[0] = "timeout"
    assert repo.list_provinces("CN")[0]["name"] == "上海市-v1"
    rows_stale, _ = repo.list_shops(
        keyword=None,
        province_code="310000000000",
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=1,
        page_size=20,
    )
    assert rows_stale[0]["name"] == "烈火-v1"
    assert repo.get_shop(7) == {"id": 7, "name": "烈火-v1"}
    assert rpc_calls == {"regions": 2, "list": 2, "detail": 2}

    now[0] += 5.0
    assert repo.list_provinces("CN")[0]["name"] == "上海市-v1"
    assert repo.get_shop(7) == {"id": 7, "name": "烈火-v1"}
    assert rpc_calls == {"regions": 2, "list": 2, "detail": 2}

    now[0] += 11.0
    mode[0] = "ok_v2"
    assert repo.list_provinces("CN")[0]["name"] == "上海市-v2"
    assert repo.get_shop(7) == {"id": 7, "name": "烈火-v2"}
    assert rpc_calls == {"regions": 3, "list": 2, "detail": 3}

    now[0] += 400.0
    mode[0] = "timeout"
    with pytest.raises(ArcadeRepositoryUnavailableError) as exc_info:
        repo.get_shop(7)
    assert exc_info.value.is_timeout is True
    assert exc_info.value.code == "arcade_store_timeout"


def test_supabase_repository_maps_timeout_network_and_429_to_unavailable_error() -> None:
    def make_repo(handler) -> SupabaseArcadeRepository:
        return SupabaseArcadeRepository(
            SupabaseRepositoryConfig(url="https://example.supabase.co", key="anon-key", timeout_seconds=3),
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out", request=request)

    with pytest.raises(ArcadeRepositoryUnavailableError) as timeout_exc:
        make_repo(timeout_handler).get_shop(1)
    assert timeout_exc.value.is_timeout is True
    assert timeout_exc.value.code == "arcade_store_timeout"
    assert timeout_exc.value.retry_after_seconds == 3

    def connect_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(ArcadeRepositoryUnavailableError) as connect_exc:
        make_repo(connect_handler).list_provinces("CN")
    assert connect_exc.value.is_timeout is False
    assert connect_exc.value.code == "arcade_store_unavailable"

    with pytest.raises(ArcadeRepositoryUnavailableError) as rl_exc:
        make_repo(
            lambda request: httpx.Response(429, text="rate limited", headers={"Retry-After": "7"})
        ).get_shop(1)
    assert rl_exc.value.retry_after_seconds == 7
    assert rl_exc.value.code == "arcade_store_unavailable"


def test_supabase_repository_cache_key_matches_rpc_payload_for_empty_region_codes() -> None:
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload)
        # Mirror SQL semantics: ``p_province_code is not null`` filters by exact code.
        if (
            payload.get("p_province_code") is not None
            or payload.get("p_city_code") is not None
            or payload.get("p_county_code") is not None
        ):
            return httpx.Response(200, json={"rows": [], "total": 0})
        return httpx.Response(
            200,
            json={"rows": [{"source_id": 7, "name": "烈火"}], "total": 1},
        )

    repo = SupabaseArcadeRepository(
        SupabaseRepositoryConfig(url="https://example.supabase.co", key="anon-key"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    empty_rows, empty_total = repo.list_shops(
        keyword=None,
        province_code="",
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=1,
        page_size=20,
    )
    assert empty_rows == [] and empty_total == 0

    all_rows, all_total = repo.list_shops(
        keyword=None,
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=1,
        page_size=20,
    )
    assert all_total == 1 and all_rows[0]["id"] == 7
    assert len(calls) == 2
    assert calls[0]["p_province_code"] == ""
    assert calls[1]["p_province_code"] is None

    # Blank keyword is normalized identically in RPC payload and cache key.
    ws_rows, ws_total = repo.list_shops(
        keyword="   ",
        province_code=None,
        city_code=None,
        county_code=None,
        has_arcades=None,
        page=1,
        page_size=20,
    )
    assert ws_total == 1 and ws_rows[0]["id"] == 7
    assert len(calls) == 2


def test_supabase_repository_purges_stale_detail_when_upstream_confirms_deleted() -> None:
    now = [100.0]
    state = ["exists"]

    def make_response(request: httpx.Request) -> httpx.Response:
        if state[0] == "exists":
            payload = json.loads(request.content)
            return httpx.Response(200, json={"source_id": payload["p_source_id"], "name": "烈火"})
        if state[0] == "deleted":
            return httpx.Response(200, json=None)
        return httpx.Response(503, text="database unavailable")

    async def async_handler(request: httpx.Request) -> httpx.Response:
        return make_response(request)

    repo = SupabaseArcadeRepository(
        SupabaseRepositoryConfig(
            url="https://example.supabase.co",
            key="anon-key",
            shop_detail_cache_ttl_seconds=60.0,
            shop_cache_stale_seconds=600.0,
        ),
        client=httpx.Client(transport=httpx.MockTransport(make_response)),
        async_client=httpx.AsyncClient(transport=httpx.MockTransport(async_handler)),
        clock=lambda: now[0],
    )

    # Sync path: 0s exists -> 61s deleted (None) -> 62s DB 503 must not resurrect stale row.
    assert repo.get_shop(7) == {"id": 7, "name": "烈火"}
    now[0] += 61.0
    state[0] = "deleted"
    assert repo.get_shop(7) is None
    now[0] += 1.0
    state[0] = "503"
    with pytest.raises(ArcadeRepositoryUnavailableError):
        repo.get_shop(7)

    # Async path: verify identical eviction behavior.
    async def check_async() -> None:
        state[0] = "exists"
        assert await repo.aget_shop(8) == {"id": 8, "name": "烈火"}
        now[0] += 61.0
        state[0] = "deleted"
        assert await repo.aget_shop(8) is None
        now[0] += 1.0
        state[0] = "503"
        with pytest.raises(ArcadeRepositoryUnavailableError):
            await repo.aget_shop(8)
        await repo.aclose()

    asyncio.run(check_async())
