"""Shared HTTP client-IP extraction helper.

Never trusts raw X-Forwarded-For / X-Real-IP headers directly; relies strictly
on Uvicorn's ProxyHeadersMiddleware resolved via FORWARDED_ALLOW_IPS.
"""

from __future__ import annotations

from ipaddress import ip_address

from fastapi import HTTPException, Request


def extract_source_ip(request: Request) -> str:
    """Return the normalized peer IP address or raise HTTP 400 if unavailable."""
    if request.client is None or not request.client.host:
        raise HTTPException(status_code=400, detail="无法确定请求来源 IP")
    source_ip = request.client.host
    try:
        address = ip_address(source_ip)
        return str(getattr(address, "ipv4_mapped", None) or address)
    except ValueError:
        # ASGI test transports and Unix sockets may use a non-IP peer name.
        return source_ip
