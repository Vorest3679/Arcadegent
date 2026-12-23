"""JSONL + Memory baseline suite (T1 single endpoints, T2 20 QPS, T3 step, T4 heavy, T5 rate limit)."""

from __future__ import annotations

import asyncio
from collections import Counter
import time
from typing import Any

import httpx

from evaluate.baseline.loadgen import VirtualUser, build_mixed_factory, provision_users, run_open_loop
from evaluate.baseline.metrics import summarize_latencies


async def run_t1_single_endpoints(base_url: str, user: VirtualUser, rounds: int = 20) -> dict[str, Any]:
    """T1: Single-request warm latency baseline across all non-agent endpoints."""
    cases: list[tuple[str, str, str, dict[str, Any] | None]] = [
        ("health", "GET", "/health", None),
        ("chat_config", "GET", "/api/chat/config", None),
        ("speech_config", "GET", "/api/speech/config", None),
        ("regions_countries", "GET", "/api/regions/countries", None),
        ("regions_provinces_cn", "GET", "/api/regions/provinces?country_code=CN", None),
        ("regions_cities_sh", "GET", "/api/regions/cities?province_code=310000000000", None),
        ("regions_counties_sh", "GET", "/api/regions/counties?city_code=310100000000", None),
        ("arcades_default_global", "GET", "/api/arcades?page=1&page_size=20", None),
        ("arcades_cn_has_arcades", "GET", "/api/arcades?country_code=CN&has_arcades=true&page=1&page_size=20", None),
        ("arcades_keyword_multi", "GET", "/api/arcades?keyword=%E4%B8%8A%E6%B5%B7%20maimai&page=1&page_size=20", None),
        ("arcades_title_maimai", "GET", "/api/arcades?title_name=maimai&page=1&page_size=20", None),
        (
            "arcades_sort_title_qty",
            "GET",
            "/api/arcades?country_code=CN&title_name=maimai&sort_by=title_quantity&sort_title_name=maimai&sort_order=desc&page=1&page_size=20",
            None,
        ),
        (
            "arcades_sort_distance",
            "GET",
            "/api/arcades?sort_by=distance&sort_order=asc&origin_lng=121.4737&origin_lat=31.2304&origin_coord_system=wgs84&page=1&page_size=20",
            None,
        ),
        ("arcades_detail_1", "GET", "/api/arcades/1", None),
        ("chat_sessions_list", "GET", "/api/chat/sessions?limit=40", None),
        ("chat_identity", "POST", "/api/chat/identity", None),
        ("reverse_geocode_no_key", "POST", "/api/location/reverse-geocode", {"lng": 121.4737, "lat": 31.2304}),
    ]
    results: dict[str, Any] = {}
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        for idx, (label, method, path, body) in enumerate(cases):
            headers = {"X-Forwarded-For": f"203.0.113.{idx + 1}", "Cookie": user.cookie_header}
            for _ in range(2):
                await client.request(method, path, headers=headers, json=body)
            lats: list[float] = []
            statuses: Counter[int] = Counter()
            size_bytes = 0
            for _ in range(rounds):
                t0 = time.perf_counter()
                r = await client.request(method, path, headers=headers, json=body)
                lats.append((time.perf_counter() - t0) * 1000.0)
                statuses[r.status_code] += 1
                size_bytes = len(r.content)
            results[label] = {
                "method": method,
                "path": path,
                "rounds": rounds,
                "statuses": dict(statuses),
                "body_bytes": size_bytes,
                "latency_ms": summarize_latencies(lats),
            }
    return results


async def run_t5b_high_cardinality_ratelimit(base_url: str, container_name: str | None) -> dict[str, Any]:
    """T5b: Unique IPs hitting /api/arcades to stress SlidingWindowRateLimiter eviction."""

    def factory(seq: int):
        b = (seq // 250) % 250
        c = (seq % 250) + 1
        ip = f"10.10.{b}.{c}"
        return (
            "arcades_unique_ip",
            "GET",
            "/api/arcades?page=1&page_size=20",
            {"X-Forwarded-For": ip},
            None,
        )

    return await run_open_loop(
        name="T5b_high_cardinality_ips_40rps",
        base_url=base_url,
        target_rps=40.0,
        duration_s=15.0,
        request_factory=factory,
        container_name=container_name,
    )


async def run_suite_jsonl(base_url: str, container_name: str | None) -> dict[str, Any]:
    """Execute T1-T5 against a JSONL + Memory backend instance."""
    report: dict[str, Any] = {"suite": "jsonl_memory", "base_url": base_url, "container": container_name}
    print("[JSONL] Provisioning 60 virtual users...", flush=True)
    users = await provision_users(base_url, 60, ip_prefix="198.51.100")

    print("[JSONL] Running T1: single-endpoint warm latency...", flush=True)
    report["T1_single_endpoints"] = await run_t1_single_endpoints(base_url, users[0], rounds=20)

    print("[JSONL] Running T2: 20 QPS sustained mixed load (60s)...", flush=True)
    report["T2_sustained_20rps_60s"] = await run_open_loop(
        name="T2_sustained_20rps_60s",
        base_url=base_url,
        target_rps=20.0,
        duration_s=60.0,
        request_factory=build_mixed_factory(users, seed=101),
        container_name=container_name,
        health_probe_interval_s=1.0,
    )
    t2 = report["T2_sustained_20rps_60s"]
    print(f"  T2 summary: {t2['achieved_rps']} rps, p99={t2['latency_ok_ms']['p99']} ms, cpu={t2['resources']}", flush=True)

    print("[JSONL] Running T3: step load (10 -> 20 -> 30 -> 40 -> 60 -> 80 RPS)...", flush=True)
    steps: list[dict[str, Any]] = []
    step_users = await provision_users(base_url, 120, ip_prefix="198.18.0")
    for rps in (10, 20, 30, 40, 60, 80):
        res = await run_open_loop(
            name=f"T3_step_{rps}rps",
            base_url=base_url,
            target_rps=float(rps),
            duration_s=20.0,
            request_factory=build_mixed_factory(step_users, seed=200 + rps),
            container_name=container_name,
            health_probe_interval_s=1.0,
        )
        steps.append(res)
        print(
            f"  step {rps} rps -> achieved={res['achieved_rps']} ok={res['success_rate_pct']}% "
            f"p50={res['latency_ok_ms']['p50']}ms p99={res['latency_ok_ms']['p99']}ms "
            f"peak_inflight={res['peak_inflight']} cpu_peak={res['resources'].get('cpu_pct_peak')}%",
            flush=True,
        )
        await asyncio.sleep(2.0)
    report["T3_step_load"] = steps

    print("[JSONL] Running T4: heavy-query dedicated 20 RPS stress...", flush=True)
    heavy_users = await provision_users(base_url, 80, ip_prefix="198.18.1")
    heavy_specs = [
        (
            "T4a_distance_sort_20rps",
            "arcades_sort_distance",
            "/api/arcades?sort_by=distance&sort_order=asc&origin_lng=121.4737&origin_lat=31.2304&origin_coord_system=wgs84&page=1&page_size=20",
        ),
        (
            "T4b_title_quantity_sort_20rps",
            "arcades_sort_title_qty",
            "/api/arcades?country_code=CN&title_name=maimai&sort_by=title_quantity&sort_title_name=maimai&sort_order=desc&page=1&page_size=20",
        ),
        (
            "T4c_keyword_multi_20rps",
            "arcades_keyword_multi",
            "/api/arcades?keyword=%E4%B8%8A%E6%B5%B7%20maimai&page=1&page_size=20",
        ),
    ]
    t4_results: list[dict[str, Any]] = []
    for sc_name, ep_label, path in heavy_specs:

        def mk(ep: str = ep_label, p: str = path):
            def _f(seq: int):
                u = heavy_users[seq % len(heavy_users)]
                return ep, "GET", p, {"X-Forwarded-For": u.ip, "Cookie": u.cookie_header}, None

            return _f

        res = await run_open_loop(
            name=sc_name,
            base_url=base_url,
            target_rps=20.0,
            duration_s=20.0,
            request_factory=mk(),
            container_name=container_name,
            health_probe_interval_s=1.0,
        )
        t4_results.append(res)
        print(
            f"  {sc_name} -> ok={res['success_rate_pct']}% p50={res['latency_ok_ms']['p50']}ms "
            f"p99={res['latency_ok_ms']['p99']}ms max={res['latency_ok_ms']['max']}ms "
            f"cpu_peak={res['resources'].get('cpu_pct_peak')}%",
            flush=True,
        )
        await asyncio.sleep(2.0)
    report["T4_heavy_queries_20rps"] = t4_results

    print("[JSONL] Running T5a: single-IP (degraded proxy / shared NAT) 20 RPS rate-limit impact...", flush=True)
    single_ip_user = (await provision_users(base_url, 1, single_ip="192.0.2.99"))[0]
    t5a = await run_open_loop(
        name="T5a_single_ip_20rps_20s",
        base_url=base_url,
        target_rps=20.0,
        duration_s=20.0,
        request_factory=build_mixed_factory([single_ip_user], seed=505),
        container_name=container_name,
    )
    report["T5a_single_ip_20rps_20s"] = t5a
    print(f"  T5a -> ok={t5a['success_rate_pct']}% 429={t5a['rate_limited_429']}", flush=True)

    print("[JSONL] Running T5b: high-cardinality IP stress on SlidingWindowRateLimiter...", flush=True)
    report["T5b_high_cardinality_ips"] = await run_t5b_high_cardinality_ratelimit(base_url, container_name)
    return report
