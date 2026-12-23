"""Supabase sync-IO baseline suite (S1 50ms, S2 200ms, S3 threadpool starvation, S4 SSE)."""

from __future__ import annotations

from typing import Any

import httpx

from evaluate.baseline.loadgen import build_mixed_factory, provision_users, run_open_loop
from evaluate.baseline.suite_sse import run_sse_stress


async def _configure_upstream(mock_url: str, *, db_latency_ms: float) -> None:
    async with httpx.AsyncClient(timeout=10.0) as mc:
        await mc.post(
            f"{mock_url}/_control/config",
            json={"db_latency_ms": db_latency_ms, "reset_stats": True},
        )


async def _fetch_upstream_stats(mock_url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10.0) as mc:
        return (await mc.get(f"{mock_url}/_control/stats")).json()


async def run_suite_supabase(base_url: str, mock_url: str, container_name: str | None) -> dict[str, Any]:
    """Execute S1-S4 against a Supabase-mode backend backed by `mock_upstream`."""
    report: dict[str, Any] = {
        "suite": "supabase_sync_io_mock",
        "base_url": base_url,
        "mock_url": mock_url,
        "container": container_name,
    }
    print("[SUPA] Provisioning 50 virtual users...", flush=True)
    users = await provision_users(base_url, 50, ip_prefix="198.18.10")

    client_ids: list[str] = []
    for u in users:
        val = u.cookie_header.split("=", 1)[1] if "=" in u.cookie_header else ""
        cid = val.split(".", 1)[0]
        if cid:
            client_ids.append(cid)
            u.session_ids = [f"s_bench_{cid[-8:]}_{i:02d}" for i in range(6)]

    async with httpx.AsyncClient(timeout=10.0) as mc:
        seed_resp = await mc.post(
            f"{mock_url}/_control/seed_clients",
            json={"client_ids": client_ids, "per_client": 6},
        )
        print("[SUPA] Seeded mock sessions:", seed_resp.json(), flush=True)

    for key, sc_name, rtt_ms, rps, dur_s, seed in [
        ("S1_50ms_20rps", "S1_supabase_50ms_20rps", 50.0, 20.0, 30.0, 301),
        ("S2a_200ms_20rps", "S2a_supabase_200ms_20rps", 200.0, 20.0, 30.0, 302),
        ("S2b_200ms_40rps", "S2b_supabase_200ms_40rps", 200.0, 40.0, 20.0, 303),
    ]:
        await _configure_upstream(mock_url, db_latency_ms=rtt_ms)
        print(f"[SUPA] Running {key}: {rtt_ms:.0f}ms RTT @ {rps:.0f} RPS ({dur_s:.0f}s)...", flush=True)
        res = await run_open_loop(
            name=sc_name,
            base_url=base_url,
            target_rps=rps,
            duration_s=dur_s,
            request_factory=build_mixed_factory(users, seed=seed, include_session_detail=True),
            container_name=container_name,
            health_probe_interval_s=1.0,
        )
        res["upstream_stats"] = await _fetch_upstream_stats(mock_url)
        report[key] = res
        print(
            f"  {key} -> ok={res['success_rate_pct']}% p50={res['latency_ok_ms']['p50']}ms "
            f"p99={res['latency_ok_ms']['p99']}ms health_p99={res['health_probes']['latency_ms']['p99']}ms "
            f"peak_db={res['upstream_stats']['peak_db_reqs']}",
            flush=True,
        )

    await _configure_upstream(mock_url, db_latency_ms=500.0)
    print("[SUPA] Running S3: 500ms slow upstream jitter @ 60 RPS (15s) -> threadpool starvation probe...", flush=True)

    def slow_factory(seq: int):
        u = users[seq % len(users)]
        if seq % 3 == 0:
            return (
                "chat_sessions_list",
                "GET",
                "/api/chat/sessions?limit=40",
                {"X-Forwarded-For": u.ip, "Cookie": u.cookie_header},
                None,
            )
        if seq % 3 == 1:
            return (
                "arcades_default",
                "GET",
                "/api/arcades?page=1&page_size=20",
                {"X-Forwarded-For": u.ip, "Cookie": u.cookie_header},
                None,
            )
        return (
            "chat_session_pin",
            "PUT",
            f"/api/chat/sessions/{u.session_ids[0]}/pin",
            {"X-Forwarded-For": u.ip, "Cookie": u.cookie_header},
            {"pinned": True},
        )

    s3 = await run_open_loop(
        name="S3_supabase_500ms_60rps_starvation",
        base_url=base_url,
        target_rps=60.0,
        duration_s=15.0,
        request_factory=slow_factory,
        container_name=container_name,
        health_probe_interval_s=0.5,
    )
    s3["upstream_stats"] = await _fetch_upstream_stats(mock_url)
    report["S3_500ms_60rps_starvation"] = s3
    print(
        f"  S3 -> ok={s3['success_rate_pct']}% p50={s3['latency_ok_ms']['p50']}ms "
        f"p99={s3['latency_ok_ms']['p99']}ms health_p50={s3['health_probes']['latency_ms']['p50']}ms "
        f"health_max={s3['health_probes']['latency_ms']['max']}ms peak_db={s3['upstream_stats']['peak_db_reqs']}",
        flush=True,
    )

    print("[SUPA] Running S4: SSE connection guard + 32 concurrent SSE + 20 RPS HTTP...", flush=True)
    report["S4_sse_concurrency"] = await run_sse_stress(base_url, mock_url, container_name)
    print(
        "  S4 ->",
        report["S4_sse_concurrency"]["guard_check"],
        report["S4_sse_concurrency"]["concurrent_sse"],
        flush=True,
    )
    return report
