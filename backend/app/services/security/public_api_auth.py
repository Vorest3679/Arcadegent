"""Caller-supplied DeepSeek API key authentication, principal derivation, and preflight.

The Public Chat API relays requests using the caller's own DeepSeek API key
(fixed to ``https://api.deepseek.com`` and ``deepseek-flash``). Plaintext keys
are never stored on disk, logged, serialized, cached, or written into session
state:

- Every caller key is deterministically mapped to an opaque, irreversible
  principal ``k_<32-hex>`` via HMAC-SHA256 with a server pepper.
- Active chat requests wrap the plaintext key in an :class:`ApiKeyLease` whose
  ``__repr__``/``__str__`` are redacted and whose :meth:`ApiKeyLease.revoke`
  clears the reference as soon as the run finishes.
- Preflight validates the key against ``GET https://api.deepseek.com/models``
  with redirects disabled, caching only ``principal -> expires_at`` in memory.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import hashlib
import hmac
import json
import re
import secrets
from time import monotonic
from typing import Any
from urllib.parse import urlparse

import httpx

DEEPSEEK_PUBLIC_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_PUBLIC_MODEL = "deepseek-flash"
DEEPSEEK_MODELS_URL = f"{DEEPSEEK_PUBLIC_BASE_URL}/models"

_API_KEY_RE = re.compile(r"^sk-[A-Za-z0-9._-]{8,256}$")
_MAX_PREFLIGHT_CACHE_ENTRIES = 4096
_CONTEXT_WINDOW_KEYS = (
    "context_window",
    "context_length",
    "max_context_length",
    "max_context_tokens",
    "input_token_limit",
)

# Preflight may optionally return the discovered context window (int) for
# DEEPSEEK_PUBLIC_MODEL, or None when unavailable.
PreflightFn = Callable[[str, float], Awaitable[int | None]]


class PublicApiAuthError(Exception):
    """Base error for Public Chat API authentication and preflight."""


class PublicApiDisabledError(PublicApiAuthError):
    """Raised when the Public Chat API master switch is disabled."""


class InvalidPublicApiKeyError(PublicApiAuthError):
    """Raised when the Bearer key is missing, malformed, or rejected upstream."""


class PublicApiUpstreamUnavailableError(PublicApiAuthError):
    """Raised when the DeepSeek preflight endpoint cannot verify the key."""


class ApiKeyLease:
    """Single-run, non-serializable container holding a caller-supplied API key."""

    __slots__ = ("_secret", "_revoked")

    def __init__(self, secret: str) -> None:
        self._secret: str | None = secret
        self._revoked: bool = False

    @property
    def active(self) -> bool:
        return not self._revoked and bool(self._secret)

    def get_secret(self) -> str:
        if self._revoked or not self._secret:
            raise RuntimeError("api_key_lease_revoked")
        return self._secret

    def get_secret_or_none(self) -> str | None:
        if self._revoked or not self._secret:
            return None
        return self._secret

    def revoke(self) -> None:
        """Clear the held key reference so subsequent calls cannot reuse it."""
        self._secret = None
        self._revoked = True

    def __repr__(self) -> str:
        return "<redacted>"

    def __str__(self) -> str:
        return "<redacted>"

    def __getstate__(self) -> object:
        raise TypeError("ApiKeyLease cannot be serialized")


def _assert_official_deepseek_models_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "api.deepseek.com" or parsed.path != "/models":
        raise ValueError("invalid_deepseek_preflight_endpoint")


def _extract_model_context_window(payload: Any, *, model: str) -> int | None:
    """Extract positive context_window tokens for ``model`` from a ``GET /models`` JSON body."""
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return None
    target = model.strip().lower()
    for item in rows:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        if not isinstance(raw_id, str) or raw_id.strip().lower() != target:
            continue
        for container in (item, item.get("top_provider")):
            if not isinstance(container, dict):
                continue
            for key in _CONTEXT_WINDOW_KEYS:
                value = container.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                    return value
    return None


async def default_deepseek_models_preflight(api_key: str, timeout_seconds: float) -> int | None:
    """Verify the caller's key against ``GET https://api.deepseek.com/models``.

    Returns the discovered context window for ``deepseek-flash`` when present so
    per-run adapters can reuse it without issuing a second ``GET /models`` call.
    """
    _assert_official_deepseek_models_url(DEEPSEEK_MODELS_URL)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    try:
        async with httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=False,
        ) as client:
            response = await client.get(DEEPSEEK_MODELS_URL, headers=headers)
    except (httpx.TimeoutException, httpx.RequestError) as exc:
        raise PublicApiUpstreamUnavailableError() from exc

    if response.status_code == 200:
        try:
            decoded = json.loads(response.text)
        except (ValueError, TypeError):
            return None
        return _extract_model_context_window(decoded, model=DEEPSEEK_PUBLIC_MODEL)
    if response.status_code in {401, 403}:
        raise InvalidPublicApiKeyError()
    # Refuse redirects (3xx) and surface upstream 429/5xx as unavailable without
    # forwarding credentials or leaking raw provider payloads.
    raise PublicApiUpstreamUnavailableError()


class PublicApiAuthService:
    """Parse caller DeepSeek keys, derive isolated principals, and run preflight."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        principal_pepper: str = "",
        preflight_timeout_seconds: float = 5.0,
        preflight_cache_seconds: float = 45.0,
        preflight_fn: PreflightFn | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._enabled = enabled
        normalized_pepper = principal_pepper.strip()
        if normalized_pepper:
            self._pepper = normalized_pepper.encode("utf-8")
            self._ephemeral_pepper = False
        else:
            self._pepper = secrets.token_bytes(32)
            self._ephemeral_pepper = True
        self._preflight_timeout_seconds = max(0.5, float(preflight_timeout_seconds))
        self._preflight_cache_seconds = max(0.0, float(preflight_cache_seconds))
        self._preflight_fn: PreflightFn = preflight_fn or default_deepseek_models_preflight
        self._clock = clock
        # Stores ONLY principal -> monotonic expiry timestamp; never plaintext keys.
        self._preflight_cache: dict[str, float] = {}
        # Shared non-sensitive model limit discovered from GET /models preflight.
        self._discovered_context_window_tokens: int | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def ephemeral_pepper(self) -> bool:
        return self._ephemeral_pepper

    @property
    def discovered_context_window_tokens(self) -> int | None:
        return self._discovered_context_window_tokens

    def ensure_enabled(self) -> None:
        if not self._enabled:
            raise PublicApiDisabledError()

    def parse_bearer_token(self, authorization: str | None) -> str:
        """Extract and syntax-check a DeepSeek API key from an Authorization header."""
        if not isinstance(authorization, str):
            raise InvalidPublicApiKeyError()
        parts = authorization.strip().split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise InvalidPublicApiKeyError()
        token = parts[1]
        if not _API_KEY_RE.fullmatch(token):
            raise InvalidPublicApiKeyError()
        return token

    def derive_principal(self, api_key: str) -> str:
        """Derive a stable, irreversible session owner ``k_<32-hex>`` from the key."""
        digest = hmac.new(self._pepper, api_key.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"k_{digest[:32]}"

    def authenticate_read(self, authorization: str | None) -> str:
        """Authenticate a read/control request and discard the plaintext key immediately."""
        self.ensure_enabled()
        token = self.parse_bearer_token(authorization)
        return self.derive_principal(token)

    def authenticate_for_chat(self, authorization: str | None) -> tuple[str, ApiKeyLease]:
        """Authenticate a chat request and wrap the key in a revocable lease."""
        self.ensure_enabled()
        token = self.parse_bearer_token(authorization)
        principal = self.derive_principal(token)
        return principal, ApiKeyLease(token)

    async def verify_lease(self, principal: str, lease: ApiKeyLease) -> None:
        """Run ``GET /models`` preflight (with short principal-only TTL cache)."""
        now = self._clock()
        expires_at = self._preflight_cache.get(principal)
        if expires_at is not None and expires_at > now:
            return
        if expires_at is not None:
            self._preflight_cache.pop(principal, None)

        try:
            discovered = await self._preflight_fn(lease.get_secret(), self._preflight_timeout_seconds)
        except InvalidPublicApiKeyError:
            self._preflight_cache.pop(principal, None)
            lease.revoke()
            raise
        except PublicApiUpstreamUnavailableError:
            lease.revoke()
            raise
        except Exception as exc:
            lease.revoke()
            raise PublicApiUpstreamUnavailableError() from exc

        if isinstance(discovered, int) and not isinstance(discovered, bool) and discovered > 0:
            self._discovered_context_window_tokens = discovered
        if self._preflight_cache_seconds > 0:
            self._prune_cache(now)
            self._preflight_cache[principal] = now + self._preflight_cache_seconds

    def invalidate_principal(self, principal: str) -> None:
        """Evict a principal from the preflight cache (e.g. after upstream 401/403)."""
        self._preflight_cache.pop(principal, None)

    def _prune_cache(self, now: float) -> None:
        if len(self._preflight_cache) < _MAX_PREFLIGHT_CACHE_ENTRIES:
            return
        expired = [k for k, exp in self._preflight_cache.items() if exp <= now]
        for key in expired:
            self._preflight_cache.pop(key, None)
        while len(self._preflight_cache) >= _MAX_PREFLIGHT_CACHE_ENTRIES:
            oldest = next(iter(self._preflight_cache))
            self._preflight_cache.pop(oldest, None)
