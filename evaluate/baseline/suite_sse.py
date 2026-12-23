"""SSE concurrency guard and active-stream + HTTP mixed stress scenario (S4)."""

from __future__ import annotations

import asyncio
from collections import Counter
import time
from typing import Any

import httpx

from evaluate.baseline.loadgen import VirtualUser, build_mixed_factory, provision_users, run_open_loop
from evaluate.baseline.metrics import summarize_latencies


async def run_sse_stress(
    base_url: str,
    mock_url: str,
    container_name: str | None,
) -> dict[str, Any]:
    """S4: Verify SSE connection guard + 32 concurrent open SSE streams under 20 RPS HTTP."""
    async with httpx.AsyncClient(timeout=10.0) as mc:
        await mc.post(
            f"{mock_url}/_control/config",
            json={"db_latency_ms": 50.0, "llm_latency_ms": 8000.0, "reset_stats": True},
        )

    guard_users = await provision_users(base_url, 3, single_ip="198.51.100.250")
    guard_results: dict[str, Any] = {}
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        r = await client.post(
            "/api/chat/sessions",
            headers={"X-Forwarded-For": guard_users[0].ip, "Cookie": guard_users[0].cookie_header},
            json={"message": "上海舞萌机厅"},
        )
        r.raise_for_status()
        dispatch_data = r.json()
        sid, rid = dispatch_data["session_id"], dispatch_data["run_id"]

        async def open_stream(_idx: int) -> int:
            try:
                async with client.stream(
                    "GET",
                    f"/api/stream/{sid}?run_id={rid}",
                    headers={"X-Forwarded-For": guard_users[0].ip, "Cookie": guard_users[0].cookie_header},
                ) as resp:
                    status = resp.status_code
                    if status == 200:
                        async for _ in resp.aiter_lines():
                            break
                        await asyncio.sleep(1.5)
                    return status
            except Exception:
                return 0

        statuses = await asyncio.gather(*(open_stream(i) for i in range(6)))
        guard_results["same_client_6_streams_statuses"] = dict(Counter(statuses))

    sse_users = await provision_users(base_url, 32, ip_prefix="198.18.20")
    http_users = await provision_users(base_url, 40, ip_prefix="198.18.21")
    active_streams = 0
    peak_streams = 0
    stream_statuses: Counter[int] = Counter()
    stream_events_received = 0
    stream_connect_ms: list[float] = []

    async def hold_sse(u: VirtualUser) -> None:
        nonlocal active_streams, peak_streams, stream_events_received
        async with httpx.AsyncClient(base_url=base_url, timeout=20.0) as c:
            disp = await c.post(
                "/api/chat/sessions",
                headers={"X-Forwarded-For": u.ip, "Cookie": u.cookie_header},
                json={"message": "测试流式连接"},
            )
            if disp.status_code != 202:
                stream_statuses[disp.status_code] += 1
                return
            d = disp.json()
            t0 = time.perf_counter()
            async with c.stream(
                "GET",
                f"/api/stream/{d['session_id']}?run_id={d['run_id']}",
                headers={"X-Forwarded-For": u.ip, "Cookie": u.cookie_header},
            ) as resp:
                stream_connect_ms.append((time.perf_counter() - t0) * 1000.0)
                stream_statuses[resp.status_code] += 1
                if resp.status_code != 200:
                    return
                active_streams += 1
                if active_streams > peak_streams:
                    peak_streams = active_streams
                try:
                    async for line in resp.aiter_lines():
                        if line.startswith("data:") or line.startswith(": keep-alive"):
                            stream_events_received += 1
                finally:
                    active_streams -= 1

    sse_tasks = [asyncio.create_task(hold_sse(u)) for u in sse_users]
    await asyncio.sleep(1.5)
    http_res = await run_open_loop(
        name="S4_http_20rps_under_32_sse",
        base_url=base_url,
        target_rps=20.0,
        duration_s=10.0,
        request_factory=build_mixed_factory(http_users, seed=909),
        container_name=container_name,
        health_probe_interval_s=1.0,
    )
    await asyncio.gather(*sse_tasks, return_exceptions=True)
    return {
        "guard_check": guard_results,
        "concurrent_sse": {
            "target_streams": len(sse_users),
            "peak_active_streams": peak_streams,
            "statuses": {str(k): v for k, v in stream_statuses.items()},
            "frames_received": stream_events_received,
            "connect_latency_ms": summarize_latencies(stream_connect_ms),
        },
        "concurrent_http_20rps": http_res,
    }
