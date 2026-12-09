"""Process-local per-source rate limit for the speech endpoint."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from math import ceil
from threading import Lock
from time import monotonic


class SpeechRateLimitExceeded(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("语音识别请求过于频繁，请稍后再试。")
        self.retry_after = retry_after


class SpeechRateLimiter:
    """Allow a fixed number of transcription requests per source IP and window.

    Like chat cooldowns, state is per process; multi-worker deployments should
    move the counters to shared storage.
    """

    def __init__(
        self,
        *,
        limit: int = 15,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._limit = max(1, limit)
        self._window_seconds = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = Lock()

    def acquire(self, *, client_ip: str) -> None:
        now = self._clock()
        with self._lock:
            if len(self._hits) > 2048:
                self._prune(now)
            hits = self._hits.setdefault(client_ip, deque())
            cutoff = now - self._window_seconds
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self._limit:
                raise SpeechRateLimitExceeded(ceil(hits[0] + self._window_seconds - now))
            hits.append(now)

    def _prune(self, now: float) -> None:
        # Bound the work done under the lock: prune a slice on each request
        # instead of scanning every tracked IP.
        cutoff = now - self._window_seconds
        for client_ip in list(self._hits)[:256]:
            hits = self._hits[client_ip]
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if not hits:
                self._hits.pop(client_ip, None)
