"""Typed error hierarchy for arcade repository availability failures."""

from __future__ import annotations

DEFAULT_RETRY_AFTER_SECONDS = 3


class ArcadeRepositoryUnavailableError(RuntimeError):
    """Transient repository failure suitable for stale fallback or HTTP 503."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "arcade_store_unavailable",
        retry_after_seconds: int = DEFAULT_RETRY_AFTER_SECONDS,
        is_timeout: bool = False,
    ) -> None:
        self.code = code
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        self.is_timeout = is_timeout
        super().__init__(message)
