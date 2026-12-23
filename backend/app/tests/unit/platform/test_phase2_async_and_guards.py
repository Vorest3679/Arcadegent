"""Unit tests for Phase 2: SSE global limit, client-aware rate limits, and async Supabase repos."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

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
