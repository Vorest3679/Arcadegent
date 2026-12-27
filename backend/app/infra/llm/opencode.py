"""OpenCode Go provider policy: official endpoint detection and anonymous session headers."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import hmac
import secrets
from urllib.parse import urlparse

OPENCODE_SESSION_HEADER = "x-opencode-session"
_OPENCODE_HOST = "opencode.ai"
_OPENCODE_GO_ROOTS = frozenset({"inference", "zen"})
_SESSION_KEY_DOMAIN = b"arcadegent:opencode-session:v1"


def is_opencode_go_url(base_url: str) -> bool:
    """Return True only for official HTTPS OpenCode Go endpoints.

    Recognizes current Console Inference paths (``/inference/go/...``) and
    legacy Zen Go paths (``/zen/go/...``) on ``opencode.ai``.
    """
    raw = base_url.strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    try:
        parsed = urlparse(raw)
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme.lower() != "https"
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        return False
    if (parsed.hostname or "").lower() != _OPENCODE_HOST:
        return False
    segments = [segment for segment in parsed.path.lower().split("/") if segment]
    return len(segments) >= 2 and segments[0] in _OPENCODE_GO_ROOTS and segments[1] == "go"


class OpenCodePolicy:
    """Emit a stable, anonymous ``x-opencode-session`` header per conversation."""

    def __init__(self, *, secret: bytes | str | None = None) -> None:
        if isinstance(secret, bytes) and secret:
            self._key = hmac.new(secret, _SESSION_KEY_DOMAIN, hashlib.sha256).digest()
        elif isinstance(secret, str) and secret.strip():
            self._key = hmac.new(
                secret.strip().encode("utf-8"),
                _SESSION_KEY_DOMAIN,
                hashlib.sha256,
            ).digest()
        else:
            self._key = secrets.token_bytes(32)

    def session_token(self, session_id: str | None) -> str:
        """Derive a stable anonymous token for ``session_id`` or an ephemeral token if absent."""
        normalized = session_id.strip() if isinstance(session_id, str) else ""
        if not normalized:
            return f"ses_{secrets.token_hex(16)}"
        digest = hmac.new(self._key, normalized.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
        return f"ses_{digest}"

    def request_headers(
        self,
        *,
        session_id: str | None,
    ) -> Mapping[str, str]:
        return {OPENCODE_SESSION_HEADER: self.session_token(session_id)}


__all__ = [
    "OPENCODE_SESSION_HEADER",
    "OpenCodePolicy",
    "is_opencode_go_url",
]
