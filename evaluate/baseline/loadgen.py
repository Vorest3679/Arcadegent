"""Open-loop HTTP load generator, virtual user provisioning, and traffic factories."""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass
import random
import time
from typing import Any, Callable

import httpx

from evaluate.baseline.metrics import ContainerMonitor, summarize_latencies

RequestSpec = tuple[str, str, str, dict[str, str], dict[str, Any] | None]
RequestFactory = Callable[[int], RequestSpec]


@dataclass
class VirtualUser:
    ip: str
    cookie_header: str
    client_id_hint: str
    session_ids: list[str]


@dataclass
class ReqOutcome:
    name: str
    status: int
    latency_ms: float
    error: str | None = None
    body_bytes: int = 0


async def provision_users(
    base_url: str,
    count: int,
    *,
    ip_prefix: str = "198.51.100",
    single_ip: str | None = None,
) -> list[VirtualUser]:
    """Mint distinct signed HttpOnly identity cookies for N virtual users."""
    users: list[VirtualUser] = []
    async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
        for i in range(count):
            client.cookies.clear()
            ip = single_ip or f"{ip_prefix}.{(i % 240) + 1}"
            resp = await client.post("/api/chat/identity", headers={"X-Forwarded-For": ip})
            if resp.status_code != 200:
                raise RuntimeError(f"identity failed for user {i}: {resp.status_code} {resp.text[:200]}")
            raw_set_cookie = resp.headers.get("set-cookie", "")
            cookie_pair = raw_set_cookie.split(";", 1)[0].strip()
            users.append(
                VirtualUser(
                    ip=ip,
                    cookie_header=cookie_pair,
                    client_id_hint=f"u{i:03d}",
                    session_ids=[],
                )
            )
    return users


def build_mixed_factory(
    users: list[VirtualUser],
    *,
    seed: int = 42,
    include_session_detail: bool = False,
) -> RequestFactory:
    """Realistic weighted mix of non-agent backend HTTP endpoints."""
    rng = random.Random(seed)
    shop_ids = [1, 2, 4, 6, 9]
    weighted_ops: list[tuple[int, str, str, str]] = [
        (13, "arcades_default", "GET", "/api/arcades?page=1&page_size=20"),
        (12, "arcades_cn", "GET", "/api/arcades?country_code=CN&has_arcades=true&page=1&page_size=20"),
        (8, "arcades_keyword", "GET", "/api/arcades?keyword=%E4%B8%8A%E6%B5%B7%20maimai&page=1&page_size=20"),
        (7, "arcades_title", "GET", "/api/arcades?title_name=chunithm&page=1&page_size=20"),
        (
            5,
            "arcades_sort_distance",
            "GET",
            "/api/arcades?sort_by=distance&sort_order=asc&origin_lng=121.4737&origin_lat=31.2304&origin_coord_system=wgs84&page=1&page_size=20",
        ),
        (
            5,
            "arcades_sort_title_qty",
            "GET",
            "/api/arcades?country_code=CN&title_name=maimai&sort_by=title_quantity&sort_title_name=maimai&sort_order=desc&page=1&page_size=20",
        ),
        (15, "arcades_detail", "GET", "/api/arcades/{shop_id}"),
        (6, "regions_countries", "GET", "/api/regions/countries"),
        (5, "regions_provinces", "GET", "/api/regions/provinces?country_code=CN"),
        (4, "regions_cities", "GET", "/api/regions/cities?province_code=310000000000"),
        (7, "chat_sessions_list", "GET", "/api/chat/sessions?limit=40"),
        (3, "chat_config", "GET", "/api/chat/config"),
        (5, "chat_identity", "POST", "/api/chat/identity"),
        (5, "health", "GET", "/health"),
    ]
    if include_session_detail:
        weighted_ops = [
            (10, "arcades_default", "GET", "/api/arcades?page=1&page_size=20"),
            (10, "arcades_cn", "GET", "/api/arcades?country_code=CN&has_arcades=true&page=1&page_size=20"),
            (10, "arcades_keyword", "GET", "/api/arcades?keyword=%E4%B8%8A%E6%B5%B7%20maimai&page=1&page_size=20"),
            (15, "arcades_detail", "GET", "/api/arcades/{shop_id}"),
            (10, "regions_countries", "GET", "/api/regions/countries"),
            (5, "regions_provinces", "GET", "/api/regions/provinces?country_code=CN"),
            (15, "chat_sessions_list", "GET", "/api/chat/sessions?limit=40"),
            (15, "chat_session_detail", "GET", "/api/chat/sessions/{session_id}"),
            (5, "chat_session_pin", "PUT", "/api/chat/sessions/{session_id}/pin"),
            (5, "health", "GET", "/health"),
        ]

    pool: list[tuple[str, str, str]] = []
    for weight, label, method, path in weighted_ops:
        pool.extend([(label, method, path)] * weight)

    def factory(seq: int) -> RequestSpec:
        user = users[seq % len(users)]
        label, method, path = pool[rng.randrange(len(pool))]
        body: dict[str, Any] | None = None
        if "{shop_id}" in path:
            path = path.format(shop_id=shop_ids[seq % len(shop_ids)])
        if "{session_id}" in path:
            sid = user.session_ids[seq % len(user.session_ids)]
            path = path.format(session_id=sid)
            if method == "PUT":
                body = {"pinned": (seq % 2 == 0)}
        headers = {"X-Forwarded-For": user.ip, "Cookie": user.cookie_header}
        return label, method, path, headers, body

    return factory


async def run_open_loop(
    *,
    name: str,
    base_url: str,
    target_rps: float,
    duration_s: float,
    request_factory: RequestFactory,
    container_name: str | None = None,
    timeout_s: float = 15.0,
    max_connections: int = 400,
    health_probe_interval_s: float | None = None,
) -> dict[str, Any]:
    """Send requests at a steady open-loop arrival rate (no coordinated omission)."""
    limits = httpx.Limits(max_connections=max_connections, max_keepalive_connections=min(200, max_connections))
    monitor = ContainerMonitor(container_name)
    outcomes: list[ReqOutcome] = []
    health_probes: list[dict[str, Any]] = []
    inflight = 0
    peak_inflight = 0

    async with httpx.AsyncClient(base_url=base_url, limits=limits, timeout=timeout_s) as client:
        probe_stop = asyncio.Event()

        async def probe_health() -> None:
            while not probe_stop.is_set():
                t0 = time.perf_counter()
                try:
                    r = await client.get("/health", timeout=5.0)
                    health_probes.append(
                        {"status": r.status_code, "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
                    )
                except Exception as exc:
                    health_probes.append(
                        {
                            "status": 0,
                            "error": type(exc).__name__,
                            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                        }
                    )
                try:
                    await asyncio.wait_for(probe_stop.wait(), timeout=health_probe_interval_s or 1.0)
                except asyncio.TimeoutError:
                    pass

        async def fire(seq: int) -> None:
            nonlocal inflight, peak_inflight
            ep_name, method, path, headers, json_body = request_factory(seq)
            inflight += 1
            if inflight > peak_inflight:
                peak_inflight = inflight
            t0 = time.perf_counter()
            try:
                if json_body is not None:
                    resp = await client.request(method, path, headers=headers, json=json_body)
                else:
                    resp = await client.request(method, path, headers=headers)
                dt = (time.perf_counter() - t0) * 1000.0
                outcomes.append(ReqOutcome(ep_name, resp.status_code, dt, body_bytes=len(resp.content)))
            except Exception as exc:
                dt = (time.perf_counter() - t0) * 1000.0
                outcomes.append(ReqOutcome(ep_name, 0, dt, error=type(exc).__name__))
            finally:
                inflight -= 1

        await monitor.start()
        probe_task = asyncio.create_task(probe_health()) if health_probe_interval_s else None

        total_planned = max(1, int(round(target_rps * duration_s)))
        interval = 1.0 / target_rps
        t_start = time.perf_counter()
        tasks: list[asyncio.Task[None]] = []
        for i in range(total_planned):
            scheduled = t_start + i * interval
            now = time.perf_counter()
            if scheduled > now:
                await asyncio.sleep(scheduled - now)
            tasks.append(asyncio.create_task(fire(i)))

        await asyncio.gather(*tasks, return_exceptions=True)
        elapsed = time.perf_counter() - t_start

        if probe_task is not None:
            probe_stop.set()
            await probe_task
        resources = await monitor.stop()

    status_counts = Counter(o.status for o in outcomes)
    err_counts = Counter(o.error for o in outcomes if o.error)
    all_lats = [o.latency_ms for o in outcomes]
    ok_lats = [o.latency_ms for o in outcomes if 200 <= o.status < 300]

    by_ep: dict[str, list[ReqOutcome]] = defaultdict(list)
    for o in outcomes:
        by_ep[o.name].append(o)

    ep_summary: dict[str, Any] = {}
    for ep, items in sorted(by_ep.items()):
        ep_ok = [x.latency_ms for x in items if 200 <= x.status < 300]
        ep_statuses = Counter(x.status for x in items)
        ep_summary[ep] = {
            "count": len(items),
            "statuses": dict(ep_statuses),
            "latency_ok_ms": summarize_latencies(ep_ok),
            "latency_all_ms": summarize_latencies([x.latency_ms for x in items]),
        }

    ok_count = sum(1 for o in outcomes if 200 <= o.status < 300)
    r429 = status_counts.get(429, 0)
    r5xx = sum(v for k, v in status_counts.items() if 500 <= k < 600)
    net_err = status_counts.get(0, 0)

    result: dict[str, Any] = {
        "scenario": name,
        "target_rps": target_rps,
        "duration_s": round(elapsed, 2),
        "total_requests": len(outcomes),
        "achieved_rps": round(len(outcomes) / elapsed, 2) if elapsed > 0 else 0.0,
        "ok_rps": round(ok_count / elapsed, 2) if elapsed > 0 else 0.0,
        "peak_inflight": peak_inflight,
        "status_counts": {str(k): v for k, v in sorted(status_counts.items())},
        "error_types": dict(err_counts),
        "success_rate_pct": round(100.0 * ok_count / len(outcomes), 2) if outcomes else 0.0,
        "rate_limited_429": r429,
        "server_err_5xx": r5xx,
        "network_or_timeout_err": net_err,
        "latency_ok_ms": summarize_latencies(ok_lats),
        "latency_all_ms": summarize_latencies(all_lats),
        "by_endpoint": ep_summary,
        "resources": resources,
    }
    if health_probes:
        probe_lats = [p["latency_ms"] for p in health_probes]
        probe_ok = sum(1 for p in health_probes if p["status"] == 200)
        result["health_probes"] = {
            "count": len(health_probes),
            "ok_count": probe_ok,
            "latency_ms": summarize_latencies(probe_lats),
            "samples": health_probes[:30],
        }
    return result
