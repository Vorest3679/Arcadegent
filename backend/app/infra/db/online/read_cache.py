"""Bounded LRU TTL cache with stale-if-error fallback and singleflight coalescing."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable
from copy import deepcopy
from dataclasses import dataclass
import logging
import threading
import time
from typing import Generic, Protocol, TypeVar

logger = logging.getLogger(__name__)

K = TypeVar("K")
V = TypeVar("V")
V_co = TypeVar("V_co", covariant=True)


class MonotonicClock(Protocol):
    """Clock source returning monotonic seconds."""

    def __call__(self) -> float: ...


class SyncLoader(Protocol[V_co]):
    """Synchronous upstream loader invoked on a cache miss."""

    def __call__(self) -> V_co: ...


class AsyncLoader(Protocol[V_co]):
    """Asynchronous upstream loader invoked on a cache miss."""

    def __call__(self) -> Awaitable[V_co]: ...


class DegradableErrorPredicate(Protocol):
    """Predicate deciding whether an exception may fall back to stale cache."""

    def __call__(self, error: BaseException) -> bool: ...


@dataclass(frozen=True)
class _CacheEntry(Generic[V]):
    value: V
    expires_at: float
    stale_until: float


class _SyncFlight(Generic[V]):
    """In-flight holder shared by concurrent sync callers for the same cache key."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.has_value = False
        self.value: V | None = None
        self.error: BaseException | None = None


def _consume_task_exception(task: asyncio.Task[object]) -> None:
    """Mark finished shared task exceptions as retrieved when all waiters cancelled."""
    if task.cancelled():
        return
    try:
        task.exception()
    except asyncio.CancelledError:
        return


class BoundedReadCache(Generic[K, V]):
    """Thread-safe and asyncio-safe bounded read cache with singleflight coalescing.

    Fresh entries are served directly with deep-copy isolation. When a fresh load
    fails with a degradable availability error and an unexpired stale entry exists,
    the stale value is served and a short refresh cooldown prevents repeated
    timeout storms against a struggling upstream.
    """

    def __init__(
        self,
        *,
        name: str,
        ttl_seconds: float,
        stale_ttl_seconds: float,
        max_entries: int,
        stale_retry_interval_seconds: float = 15.0,
        cache_none: bool = False,
        clock: MonotonicClock = time.monotonic,
    ) -> None:
        self._name = name
        self._ttl_seconds = max(0.0, float(ttl_seconds))
        self._stale_ttl_seconds = max(0.0, float(stale_ttl_seconds))
        self._max_entries = max(1, int(max_entries))
        retry_interval = max(0.0, float(stale_retry_interval_seconds))
        self._stale_retry_interval_seconds = (
            min(retry_interval, self._ttl_seconds) if self._ttl_seconds > 0 else 0.0
        )
        self._cache_none = cache_none
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[K, _CacheEntry[V]] = OrderedDict()
        self._sync_inflight: dict[K, _SyncFlight[V]] = {}
        self._async_inflight: dict[tuple[asyncio.AbstractEventLoop, K], asyncio.Task[V]] = {}
        self._hits = 0
        self._misses = 0
        self._coalesced = 0
        self._stale_fallbacks = 0

    def peek_fresh(self, key: K) -> tuple[bool, V | None]:
        """Return ``(True, deepcopy(value))`` if a fresh entry exists, else ``(False, None)``."""
        if self._ttl_seconds <= 0:
            return False, None
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry.expires_at > now:
                self._entries.move_to_end(key)
                self._hits += 1
                return True, deepcopy(entry.value)
        return False, None

    def _store(self, key: K, value: V) -> None:
        if self._ttl_seconds <= 0:
            return
        if value is None and not self._cache_none:
            # Upstream explicitly confirmed absence (e.g. deleted shop); purge
            # any prior stale entry so a later outage cannot resurrect it.
            with self._lock:
                self._entries.pop(key, None)
            return
        now = self._clock()
        expires_at = now + self._ttl_seconds
        stale_until = expires_at + self._stale_ttl_seconds
        entry = _CacheEntry(
            value=deepcopy(value),
            expires_at=expires_at,
            stale_until=stale_until,
        )
        with self._lock:
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def _fallback_stale(self, key: K) -> tuple[bool, V | None]:
        if self._ttl_seconds <= 0 or self._stale_ttl_seconds <= 0:
            return False, None
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return False, None
            if entry.stale_until <= now:
                self._entries.pop(key, None)
                return False, None
            # Extend next probe time briefly so a prolonged outage does not stall
            # every request behind repeated upstream timeouts.
            next_probe_at = min(now + self._stale_retry_interval_seconds, entry.stale_until)
            self._entries[key] = _CacheEntry(
                value=entry.value,
                expires_at=max(entry.expires_at, next_probe_at),
                stale_until=entry.stale_until,
            )
            self._entries.move_to_end(key)
            self._stale_fallbacks += 1
            return True, deepcopy(entry.value)

    def get_or_load_sync(
        self,
        key: K,
        loader: SyncLoader[V],
        *,
        is_degradable: DegradableErrorPredicate,
    ) -> V:
        """Read from fresh cache or coalesce concurrent sync loads for ``key``."""
        flight: _SyncFlight[V] | None = None
        is_leader = False
        now = self._clock()
        with self._lock:
            if self._ttl_seconds > 0:
                entry = self._entries.get(key)
                if entry is not None and entry.expires_at > now:
                    self._entries.move_to_end(key)
                    self._hits += 1
                    return deepcopy(entry.value)
            existing = self._sync_inflight.get(key)
            if existing is not None:
                self._coalesced += 1
                flight = existing
            else:
                self._misses += 1
                flight = _SyncFlight()
                self._sync_inflight[key] = flight
                is_leader = True

        if not is_leader:
            flight.event.wait()
            if flight.error is not None:
                raise flight.error
            return deepcopy(flight.value)  # type: ignore[return-value]

        try:
            value = loader()
            self._store(key, value)
            flight.value = deepcopy(value)
            flight.has_value = True
            return deepcopy(value)
        except BaseException as exc:
            if isinstance(exc, Exception) and is_degradable(exc):
                found, stale_value = self._fallback_stale(key)
                if found:
                    logger.warning(
                        "arcade_cache.stale_fallback cache=%s error_type=%s",
                        self._name,
                        type(exc).__name__,
                    )
                    flight.value = deepcopy(stale_value)
                    flight.has_value = True
                    return stale_value  # type: ignore[return-value]
            flight.error = exc
            raise
        finally:
            with self._lock:
                if self._sync_inflight.get(key) is flight:
                    self._sync_inflight.pop(key, None)
            flight.event.set()

    async def get_or_load_async(
        self,
        key: K,
        loader: AsyncLoader[V],
        *,
        is_degradable: DegradableErrorPredicate,
    ) -> V:
        """Read from fresh cache or coalesce concurrent async loads for ``key``."""
        loop = asyncio.get_running_loop()
        flight_key = (loop, key)
        now = self._clock()
        task: asyncio.Task[V]
        with self._lock:
            if self._ttl_seconds > 0:
                entry = self._entries.get(key)
                if entry is not None and entry.expires_at > now:
                    self._entries.move_to_end(key)
                    self._hits += 1
                    return deepcopy(entry.value)
            existing = self._async_inflight.get(flight_key)
            if existing is not None and not existing.done():
                self._coalesced += 1
                task = existing
            else:
                self._misses += 1

                async def _run() -> V:
                    try:
                        value = await loader()
                    except Exception as exc:
                        if is_degradable(exc):
                            found, stale_value = self._fallback_stale(key)
                            if found:
                                logger.warning(
                                    "arcade_cache.stale_fallback cache=%s error_type=%s",
                                    self._name,
                                    type(exc).__name__,
                                )
                                return stale_value  # type: ignore[return-value]
                        raise
                    self._store(key, value)
                    return deepcopy(value)

                task = loop.create_task(_run())
                self._async_inflight[flight_key] = task

                def _cleanup(finished: asyncio.Task[V]) -> None:
                    with self._lock:
                        if self._async_inflight.get(flight_key) is finished:
                            self._async_inflight.pop(flight_key, None)
                    _consume_task_exception(finished)

                task.add_done_callback(_cleanup)

        # Shield the shared task so one disconnecting client does not abort the
        # upstream fetch for other coalesced waiters.
        result = await asyncio.shield(task)
        return deepcopy(result)

    async def aclose(self) -> None:
        """Cancel and await any pending async singleflight tasks on the active loop."""
        loop = asyncio.get_running_loop()
        with self._lock:
            tasks = [
                task
                for (task_loop, _), task in list(self._async_inflight.items())
                if task_loop is loop
            ]
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def stats(self) -> dict[str, int]:
        """Return sanitized integer cache metrics for internal diagnostics."""
        with self._lock:
            return {
                "entries": len(self._entries),
                "max_entries": self._max_entries,
                "hits": self._hits,
                "misses": self._misses,
                "coalesced": self._coalesced,
                "stale_fallbacks": self._stale_fallbacks,
            }
