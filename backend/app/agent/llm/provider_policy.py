"""Provider differentiation policy protocol and header merge safeguards."""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Protocol, runtime_checkable

# RFC 7230 field-name token characters.
_HEADER_NAME_PATTERN = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+$")

# Headers owned by ProviderAdapter or carrying credentials / HTTP framing.
# Policies must never supply or override these.
PROTECTED_REQUEST_HEADERS: frozenset[str] = frozenset(
    {
        "accept",
        "api-key",
        "authorization",
        "connection",
        "content-length",
        "content-type",
        "cookie",
        "host",
        "proxy-authorization",
        "transfer-encoding",
        "x-api-key",
    }
)


@runtime_checkable
class ProviderPolicy(Protocol):
    """Provider-specific request adaptation hook injected into ``ProviderAdapter``."""

    def request_headers(
        self,
        *,
        session_id: str | None,
    ) -> Mapping[str, str]: ...


def resolve_policy_headers(
    policy: ProviderPolicy | None,
    *,
    session_id: str | None,
    auth_header: str = "Authorization",
) -> dict[str, str]:
    """Validate and return extra request headers emitted by ``policy``.

    Raises ``TypeError`` or ``ValueError`` when a policy returns non-string
    entries, invalid/control characters, duplicate header names (ignoring case),
    or attempts to set authentication or HTTP framing headers.
    """
    if policy is None:
        return {}
    raw_headers = policy.request_headers(session_id=session_id)
    if not raw_headers:
        return {}
    if not isinstance(raw_headers, Mapping):
        raise TypeError("provider policy request_headers must return a mapping")

    protected = PROTECTED_REQUEST_HEADERS
    normalized_auth = auth_header.strip().lower()
    if normalized_auth:
        protected = protected | {normalized_auth}

    validated: dict[str, str] = {}
    seen_lower: set[str] = set()
    for raw_name, raw_value in raw_headers.items():
        if not isinstance(raw_name, str) or not isinstance(raw_value, str):
            raise TypeError("provider policy headers must map str to str")
        name = raw_name.strip()
        value = raw_value.strip()
        if not name or not _HEADER_NAME_PATTERN.fullmatch(name):
            raise ValueError("provider policy emitted an invalid header name")
        if not value or any(ch in value for ch in ("\r", "\n", "\x00")):
            raise ValueError("provider policy emitted an invalid header value")
        lowered = name.lower()
        if lowered in protected:
            raise ValueError(f"provider policy cannot set protected header: {lowered}")
        if lowered in seen_lower:
            raise ValueError(f"provider policy emitted duplicate header: {lowered}")
        seen_lower.add(lowered)
        validated[name] = value
    return validated


__all__ = [
    "PROTECTED_REQUEST_HEADERS",
    "ProviderPolicy",
    "resolve_policy_headers",
]
