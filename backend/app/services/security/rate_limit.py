"""Process-local rate limiters and SSE concurrency guard for HTTP/stream endpoints."""

from __future__ import annotations

from collections import OrderedDict, deque
from collections.abc import Callable
from math import ceil
from threading import Lock
from time import monotonic


class RateLimitExceeded(Exception):
    """Raised when an IP or client exceeds a sliding-window quota."""

    def __init__(self, *, retry_after: int, detail: str) -> None:
        super().__init__(detail)
        self.retry_after = max(1, retry_after)
        self.detail = detail


class SlidingWindowRateLimiter:
    """Thread-safe bounded sliding-window rate limiter keyed by opaque identity."""

    def __init__(
        self,
        *,
        limit: int,
        window_seconds: float = 60.0,
        detail: str = "请求过于频繁，请稍后重试。",
        max_keys: int = 8192,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be > 0")
        self._limit = limit
        self._window = window_seconds
        self._detail = detail
        self._max_keys = max(64, max_keys)
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = Lock()

    @property
    def limit(self) -> int:
        return self._limit

    def acquire(self, key: str, *, limit_override: int | None = None) -> None:
        effective_limit = self._limit if limit_override is None else max(1, limit_override)
        now = self._clock()
        cutoff = now - self._window
        with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                bucket = deque()
                self._hits[key] = bucket
            else:
                self._hits.move_to_end(key)
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= effective_limit:
                retry_after = ceil(bucket[0] + self._window - now)
                raise RateLimitExceeded(retry_after=retry_after, detail=self._detail)
            bucket.append(now)
            self._evict_overflow(cutoff)

    def _evict_overflow(self, cutoff: float) -> None:
        while len(self._hits) > self._max_keys:
            oldest_key, oldest_bucket = next(iter(self._hits.items()))
            while oldest_bucket and oldest_bucket[0] <= cutoff:
                oldest_bucket.popleft()
            self._hits.pop(oldest_key, None)


class SSEConnectionLimitExceeded(Exception):
    """Raised when a client or IP opens too many concurrent SSE streams."""

    def __init__(self, detail: str = "当前实时连接数已达上限，请关闭多余标签页后重试。") -> None:
        super().__init__(detail)
        self.detail = detail


class SSEConnectionGuard:
    """Track active SSE connections per authenticated client, per source IP, and globally."""

    def __init__(
        self,
        *,
        max_per_client: int = 4,
        max_per_ip: int = 8,
        max_total: int = 200,
    ) -> None:
        self._max_per_client = max(1, max_per_client)
        self._max_per_ip = max(1, max_per_ip)
        self._max_total = max(1, max_total)
        self._total = 0
        self._by_client: dict[str, int] = {}
        self._by_ip: dict[str, int] = {}
        self._lock = Lock()

    def acquire(self, *, client_id: str, source_ip: str) -> None:
        with self._lock:
            client_count = self._by_client.get(client_id, 0)
            ip_count = self._by_ip.get(source_ip, 0)
            if (
                self._total >= self._max_total
                or client_count >= self._max_per_client
                or ip_count >= self._max_per_ip
            ):
                raise SSEConnectionLimitExceeded()
            self._total += 1
            self._by_client[client_id] = client_count + 1
            self._by_ip[source_ip] = ip_count + 1

    def release(self, *, client_id: str, source_ip: str) -> None:
        with self._lock:
            self._total = max(0, self._total - 1)
            client_next = self._by_client.get(client_id, 0) - 1
            if client_next > 0:
                self._by_client[client_id] = client_next
            else:
                self._by_client.pop(client_id, None)
            ip_next = self._by_ip.get(source_ip, 0) - 1
            if ip_next > 0:
                self._by_ip[source_ip] = ip_next
            else:
                self._by_ip.pop(source_ip, None)
