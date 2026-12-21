"""Shared HTTP, validation and truncation helpers for DeepSeek web tools."""

from __future__ import annotations

from typing import Protocol
from urllib.parse import SplitResult, urlsplit, urlunsplit

import httpx

ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_PORTS = {"http": 80, "https": 443}
DEFAULT_MAX_TITLE_CHARS = 512
DEFAULT_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class ApiKeyProvider(Protocol):
    """Supplies an ephemeral API key (returns ``None`` once revoked)."""

    def __call__(self) -> str | None: ...


class RateLimitCheck(Protocol):
    """Returns retry-after seconds when limited, or ``None`` when allowed."""

    def __call__(self, key: str) -> int | None: ...


def validate_base_url(raw: str, *, error_code: str) -> str:
    """Validate an http(s) base URL with host and optional valid port."""
    trimmed = raw.strip()
    try:
        parsed = urlsplit(trimmed)
        _ = parsed.port
    except ValueError:
        raise ValueError(error_code) from None
    if parsed.scheme.lower() not in ALLOWED_SCHEMES or not parsed.hostname:
        raise ValueError(error_code)
    return trimmed


def format_host(parsed: SplitResult) -> str:
    hostname = parsed.hostname or ""
    if not hostname:
        return ""
    if ":" in hostname:
        return f"[{hostname}]"
    return hostname


def derive_tool_endpoint(base_url: str, tool_name: str) -> str:
    """Derive ``<base>/v1/tools/<tool_name>`` cleanly across root, ``/v1`` and full URLs."""
    parsed = urlsplit(base_url.strip())
    path = parsed.path.rstrip("/")
    full_suffix = f"/v1/tools/{tool_name}"
    if path.endswith(full_suffix):
        target_path = path
    elif path.endswith("/v1"):
        target_path = f"{path}/tools/{tool_name}"
    else:
        target_path = f"{path}{full_suffix}"
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, target_path, "", ""))


def truncate_text(raw: object, limit: int) -> str:
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if len(text) <= limit:
        return text
    return f"{text[: max(1, limit - 1)].rstrip()}…"


async def read_bounded_bytes(
    response: httpx.Response,
    max_bytes: int,
    *,
    on_too_large: type[Exception],
    too_large_args: tuple[object, ...],
) -> bytes:
    """Stream an HTTP response body while enforcing a hard byte limit."""
    raw_length = response.headers.get("content-length")
    if raw_length is not None:
        try:
            declared = int(raw_length)
        except ValueError:
            declared = -1
        if declared > max_bytes:
            raise on_too_large(*too_large_args)
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise on_too_large(*too_large_args)
        chunks.append(chunk)
    return b"".join(chunks)


__all__ = [
    "ALLOWED_SCHEMES",
    "ApiKeyProvider",
    "DEFAULT_MAX_RESPONSE_BYTES",
    "DEFAULT_MAX_TITLE_CHARS",
    "DEFAULT_PORTS",
    "RateLimitCheck",
    "derive_tool_endpoint",
    "format_host",
    "read_bounded_bytes",
    "truncate_text",
    "validate_base_url",
]
