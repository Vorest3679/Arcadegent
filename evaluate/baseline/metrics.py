"""Latency percentiles, memory unit parsing, and Docker container resource sampling."""

from __future__ import annotations

import asyncio
import math
import re
import statistics
import subprocess
import time
from typing import Any


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return ordered[int(k)]
    return ordered[f] * (c - k) + ordered[c] * (k - f)


def summarize_latencies(lat_ms: list[float]) -> dict[str, float]:
    if not lat_ms:
        return {"avg": 0.0, "p50": 0.0, "p90": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    return {
        "avg": round(statistics.fmean(lat_ms), 2),
        "p50": round(percentile(lat_ms, 50), 2),
        "p90": round(percentile(lat_ms, 90), 2),
        "p95": round(percentile(lat_ms, 95), 2),
        "p99": round(percentile(lat_ms, 99), 2),
        "max": round(max(lat_ms), 2),
    }


def parse_mem_mib(raw: str) -> float:
    """Parse Docker stats memory string such as '142.3MiB / 1GiB' into MiB."""
    head = raw.split("/")[0].strip()
    m = re.match(r"^([0-9.]+)\s*([A-Za-z]+)$", head)
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "b":
        return val / (1024 * 1024)
    if unit in {"kb", "kib"}:
        return val / 1024.0
    if unit in {"mb", "mib"}:
        return val
    if unit in {"gb", "gib"}:
        return val * 1024.0
    return val


class ContainerMonitor:
    """Poll `docker stats --no-stream` in background while a benchmark runs."""

    def __init__(self, container_name: str | None, interval_s: float = 1.0) -> None:
        self._container = container_name
        self._interval = interval_s
        self._samples: list[dict[str, Any]] = []
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if not self._container:
            return
        self._samples.clear()
        self._stop.clear()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> dict[str, Any]:
        if not self._container or self._task is None:
            return {}
        self._stop.set()
        await self._task
        self._task = None
        if not self._samples:
            return {}
        cpus = [s["cpu_pct"] for s in self._samples]
        mems = [s["mem_mib"] for s in self._samples]
        pids = [s["pids"] for s in self._samples]
        return {
            "samples": len(self._samples),
            "cpu_pct_avg": round(statistics.fmean(cpus), 2),
            "cpu_pct_peak": round(max(cpus), 2),
            "mem_mib_avg": round(statistics.fmean(mems), 2),
            "mem_mib_peak": round(max(mems), 2),
            "pids_peak": max(pids),
        }

    async def _loop(self) -> None:
        while not self._stop.is_set():
            sample = await asyncio.to_thread(self._read_once)
            if sample is not None:
                self._samples.append(sample)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._interval)
            except asyncio.TimeoutError:
                pass

    def _read_once(self) -> dict[str, Any] | None:
        try:
            out = subprocess.check_output(
                [
                    "docker",
                    "stats",
                    "--no-stream",
                    "--format",
                    "{{.CPUPerc}}|{{.MemUsage}}|{{.PIDs}}",
                    str(self._container),
                ],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            ).strip()
        except Exception:
            return None
        parts = out.split("|")
        if len(parts) != 3:
            return None
        try:
            cpu = float(parts[0].strip().rstrip("%"))
            mem = parse_mem_mib(parts[1].strip())
            pids = int(parts[2].strip())
        except ValueError:
            return None
        return {"ts": time.time(), "cpu_pct": cpu, "mem_mib": mem, "pids": pids}
