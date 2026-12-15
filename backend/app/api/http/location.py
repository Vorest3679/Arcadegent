"""HTTP API layer: browser location reverse-geocoding for chat context."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import get_container
from app.api.request_ip import extract_source_ip
from app.core.container import AppContainer
from app.protocol.messages import ReverseGeocodeRequest, ReverseGeocodeResponse
from app.services.security.rate_limit import RateLimitExceeded

router = APIRouter(prefix="/api/location", tags=["location"])


@router.post("/reverse-geocode", response_model=ReverseGeocodeResponse)
def reverse_geocode(
    request: ReverseGeocodeRequest,
    http_request: Request,
    container: AppContainer = Depends(get_container),
) -> ReverseGeocodeResponse:
    source_ip = extract_source_ip(http_request)
    try:
        container.reverse_geocode_rate_limiter.acquire(source_ip)
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=429,
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    return container.reverse_geocoder.reverse_geocode(request)
