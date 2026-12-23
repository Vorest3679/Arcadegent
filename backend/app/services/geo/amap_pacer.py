"""Shared process-local QPS pacer and bounded FIFO queue for all AMap calls.

AMap personal accounts enforce a strict 3 QPS ceiling shared across Web Service
REST APIs (geocode, reverse-geocode, direction) and the AMap MCP Server. This
pacer coordinates both synchronous worker threads and asyncio coroutines via
lock-free time-slot reservation so burst traffic queues smoothly instead of
tripping ``infocode=10021`` (``CUQPS_HAS_EXCEEDED_THE_LIMIT``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import threading
import time
from typing import Any

AMAP_QPS_ERROR_CODES = frozenset({"10021", "10004"})


class AMapQueueFullError(RuntimeError):
    """Raised when the bounded AMap pacing queue is saturated."""


def is_amap_qps_error(payload: Any) -> bool:
    """Return True when an AMap JSON body indicates a transient QPS/frequency error."""
    if not isinstance(payload, dict):
        return False
    if str(payload.get("status") or "") == "1":
        return False
    return str(payload.get("infocode") or "") in AMAP_QPS_ERROR_CODES


class AMapRequestPacer:
    """Bounded FIFO time-slot pacer shared by sync and async AMap callers."""

    def __init__(
        self,
        *,
        max_qps: float = 2.8,
        max_queue_size: int = 30,
        max_wait_seconds: float = 8.0,
        max_qps_retries: int = 2,
        clock: Callable[[], float] = time.monotonic,
        sleep_sync: Callable[[float], None] = time.sleep,
    ) -> None:
        self._max_qps = max(0.0, float(max_qps))
        self._interval = 1.0 / self._max_qps if self._max_qps > 0 else 0.0
        self._max_queue_size = max(1, int(max_queue_size))
        self._max_wait_seconds = max(0.0, float(max_wait_seconds))
        self._max_qps_retries = max(0, int(max_qps_retries))
        self._clock = clock
        self._sleep_sync = sleep_sync
        self._lock = threading.Lock()
        self._next_slot_at = 0.0
        self._queued = 0

    @property
    def max_qps_retries(self) -> int:
        return self._max_qps_retries

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "max_qps": self._max_qps,
                "queued": self._queued,
                "max_queue_size": self._max_queue_size,
            }

    def _reserve_slot(self) -> float:
        if self._interval <= 0:
            return 0.0
        with self._lock:
            if self._queued >= self._max_queue_size:
                raise AMapQueueFullError("amap_queue_full")
            now = self._clock()
            slot_at = max(now, self._next_slot_at)
            wait = slot_at - now
            if self._max_wait_seconds > 0 and wait > self._max_wait_seconds:
                raise AMapQueueFullError("amap_queue_wait_exceeded")
            self._next_slot_at = slot_at + self._interval
            if wait > 0:
                self._queued += 1
            return wait

    def _release_queued(self) -> None:
        with self._lock:
            self._queued = max(0, self._queued - 1)

    def penalize(self, extra_seconds: float = 0.5) -> None:
        """Push the next dispatch slot forward after an upstream 10021/10004 response."""
        if self._interval <= 0 or extra_seconds <= 0:
            return
        with self._lock:
            now = self._clock()
            self._next_slot_at = max(self._next_slot_at, now) + extra_seconds

    def acquire_sync(self) -> None:
        wait = self._reserve_slot()
        if wait > 0:
            try:
                self._sleep_sync(wait)
            finally:
                self._release_queued()

    async def acquire_async(self) -> None:
        wait = self._reserve_slot()
        if wait > 0:
            try:
                await asyncio.sleep(wait)
            finally:
                self._release_queued()


_shared_pacer_lock = threading.Lock()
_shared_pacer: AMapRequestPacer | None = None


def configure_shared_amap_pacer(
    *,
    max_qps: float = 2.8,
    max_queue_size: int = 30,
    max_wait_seconds: float = 8.0,
    max_qps_retries: int = 2,
) -> AMapRequestPacer:
    """Install and return the process-wide shared AMap pacer configured by host wiring."""
    global _shared_pacer
    pacer = AMapRequestPacer(
        max_qps=max_qps,
        max_queue_size=max_queue_size,
        max_wait_seconds=max_wait_seconds,
        max_qps_retries=max_qps_retries,
    )
    with _shared_pacer_lock:
        _shared_pacer = pacer
    return pacer


def get_shared_amap_pacer() -> AMapRequestPacer | None:
    """Return the host-configured shared AMap pacer, or None if not configured."""
    with _shared_pacer_lock:
        return _shared_pacer
