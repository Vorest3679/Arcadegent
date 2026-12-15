"""Signed HttpOnly cookie identity for anonymous chat sessions.

Keeps client identity verification strictly in the HTTP/SSE transport layer so
the agent kernel remains free of web/cookie concerns.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

from fastapi import HTTPException, Request, Response

CLIENT_COOKIE_NAME = "arcadegent_cid"
CLIENT_COOKIE_MAX_AGE_SECONDS = 30 * 24 * 3600
SAFE_IDENTIFIER_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
SAFE_IDENTIFIER_RE = re.compile(SAFE_IDENTIFIER_PATTERN)


def is_safe_identifier(value: str | None) -> bool:
    """Return True when ``value`` matches the strict session/client id whitelist."""
    return isinstance(value, str) and bool(SAFE_IDENTIFIER_RE.fullmatch(value))


class ClientIdentityManager:
    """Mint, sign and verify HMAC-SHA256 client identity cookies."""

    def __init__(self, *, secret: str = "", secure_cookie: bool = False) -> None:
        normalized = secret.strip()
        if normalized:
            self._key = normalized.encode("utf-8")
            self._ephemeral_secret = False
        else:
            self._key = secrets.token_bytes(32)
            self._ephemeral_secret = True
        self._secure_cookie = secure_cookie

    @property
    def ephemeral_secret(self) -> bool:
        """True when no persistent secret was configured and a process-local key is used."""
        return self._ephemeral_secret

    @staticmethod
    def mint_client_id() -> str:
        """Generate a cryptographically random opaque client identifier."""
        return f"c_{secrets.token_hex(16)}"

    def _signature(self, client_id: str) -> str:
        digest = hmac.new(self._key, client_id.encode("utf-8"), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    def sign(self, client_id: str) -> str:
        """Sign a validated client id into ``<client_id>.<signature>``."""
        if not is_safe_identifier(client_id):
            raise ValueError("invalid_client_id")
        return f"{client_id}.{self._signature(client_id)}"

    def verify(self, token: str | None) -> str | None:
        """Verify a signed cookie value and return its client id, or ``None``."""
        if not isinstance(token, str) or "." not in token:
            return None
        parts = token.split(".")
        if len(parts) != 2:
            return None
        client_id, supplied_sig = parts
        if not is_safe_identifier(client_id) or not supplied_sig or not supplied_sig.isascii():
            return None
        expected_sig = self._signature(client_id)
        if not hmac.compare_digest(supplied_sig.encode("utf-8"), expected_sig.encode("utf-8")):
            return None
        return client_id

    def extract_client_id(self, request: Request) -> str | None:
        """Extract and verify the authenticated client id from the request cookie."""
        return self.verify(request.cookies.get(CLIENT_COOKIE_NAME))

    def require_client_id(self, request: Request) -> str:
        """Return the authenticated client id or raise HTTP 401."""
        client_id = self.extract_client_id(request)
        if client_id is None:
            raise HTTPException(status_code=401, detail="缺少有效的客户端身份凭证，请刷新页面重试。")
        return client_id

    def set_cookie(
        self,
        response: Response,
        client_id: str,
        *,
        request: Request | None = None,
    ) -> None:
        """Attach the signed HttpOnly identity cookie to ``response``."""
        is_https = request is not None and request.url.scheme == "https"
        response.set_cookie(
            key=CLIENT_COOKIE_NAME,
            value=self.sign(client_id),
            max_age=CLIENT_COOKIE_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=self._secure_cookie or is_https,
            path="/",
        )
