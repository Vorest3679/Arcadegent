"""Protocol DTOs for Public Chat API v1.

Fields follow a strictly additive compatibility policy. Request models use
``extra="forbid"`` so caller-supplied ``client_id``, ``model``, ``base_url``,
or ``provider`` overrides are rejected with HTTP 422 rather than silently
ignored.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.protocol.image_validation import HARD_MAX_IMAGE_COUNT
from app.protocol.messages import (
    ArcadeGeoDto,
    ArcadeTitleSummaryDto,
    ChatImageInput,
    ChatSessionDetailDto,
    ChatSessionStatusType,
    ClientLocationContext,
    IntentType,
    RouteSummaryDto,
    ThinkingEffortType,
)
from app.session.models import RunStatus

PUBLIC_PROTOCOL_VERSION: Literal[1] = 1

PublicReplySourceType = Literal["model", "fallback", "partial"]
PublicStreamEventName = Literal[
    "run.state",
    "message.delta",
    "message.completed",
    "tool",
    "usage",
    "result",
    "reset",
]


class PublicChatRequest(BaseModel):
    """Public Chat API v1 turn submission request.

    Matches the web chat request parameters (excluding ``client_id``) while
    adding public protocol controls (``protocol_version``, ``request_id``,
    ``stream``).
    """

    model_config = ConfigDict(extra="forbid")

    protocol_version: Literal[1] = PUBLIC_PROTOCOL_VERSION
    session_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]{1,64}$",
    )
    request_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9._:-]{1,64}$",
    )
    stream: bool = False
    message: str = Field(default="", max_length=2000)
    images: list[ChatImageInput] = Field(default_factory=list, max_length=HARD_MAX_IMAGE_COUNT)
    intent: IntentType | None = None
    shop_id: int | None = None
    location: ClientLocationContext | None = None
    keyword: str | None = Field(default=None, max_length=128)
    province_code: str | None = Field(default=None, max_length=32)
    city_code: str | None = Field(default=None, max_length=32)
    county_code: str | None = Field(default=None, max_length=32)
    page_size: int = Field(default=5, ge=1, le=50)
    reasoning_effort: ThinkingEffortType | None = None
    disabled_tools: list[
        Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_*?-]{1,64}$")]
    ] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def _require_message_or_images(self) -> "PublicChatRequest":
        if not self.message.strip() and not self.images:
            raise ValueError("消息内容和图片附件不能同时为空。")
        return self


class PublicUsageDto(BaseModel):
    """Aggregated token usage for a public API run."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_hit_tokens: int = 0
    calls: int = 0


class PublicErrorDetail(BaseModel):
    """Stable, sanitized error object exposed by Public Chat API v1."""

    code: str
    message: str
    retry_after_seconds: int | None = None


class PublicErrorResponse(BaseModel):
    """Top-level JSON error response for non-2xx Public Chat API responses."""

    protocol_version: Literal[1] = PUBLIC_PROTOCOL_VERSION
    error: PublicErrorDetail


class PublicArcadeShopDto(BaseModel):
    """Compact public arcade summary shared by sync and SSE results."""

    id: int
    name: str
    address: str | None = None
    county_name: str | None = None
    titles: list[ArcadeTitleSummaryDto] = Field(default_factory=list)
    price: str | int | float | None = None
    open_hours: str | None = None
    distance_m: int | None = None
    geo: ArcadeGeoDto | None = None


class PublicChatResult(BaseModel):
    """Structured final output of a completed or degraded public chat run."""

    reply: str
    intent: IntentType
    shops: list[PublicArcadeShopDto] = Field(default_factory=list)
    route: RouteSummaryDto | None = None
    reply_source: PublicReplySourceType = "model"


class PublicStreamChatResult(PublicChatResult):
    """SSE terminal result payload with frontend map context fields."""

    client_location: ClientLocationContext | None = None
    destination: PublicArcadeShopDto | None = None


class PublicChatResponse(BaseModel):
    """Synchronous (or 202 timeout) response for ``POST /api/v1/chat``."""

    protocol_version: Literal[1] = PUBLIC_PROTOCOL_VERSION
    session_id: str
    run_id: str
    status: RunStatus
    result: PublicStreamChatResult | PublicChatResult | None = None
    usage: PublicUsageDto | None = None
    error: PublicErrorDetail | None = None


class PublicSessionResponse(BaseModel):
    """Sanitized session snapshot returned by ``GET /api/v1/chat/sessions/{session_id}``."""

    protocol_version: Literal[1] = PUBLIC_PROTOCOL_VERSION
    session: ChatSessionDetailDto
    run_id: str | None = None
    status: RunStatus | None = None
    result: PublicChatResult | None = None
    usage: PublicUsageDto | None = None
    error: PublicErrorDetail | None = None


class PublicCancelResponse(BaseModel):
    """Cancellation acknowledgement for ``POST .../runs/{run_id}/cancel``."""

    protocol_version: Literal[1] = PUBLIC_PROTOCOL_VERSION
    session_id: str
    run_id: str
    status: RunStatus
    session_status: ChatSessionStatusType


class PublicStreamEvent(BaseModel):
    """Projected public SSE envelope emitted on ``stream=true`` and ``GET .../events``."""

    protocol_version: Literal[1] = PUBLIC_PROTOCOL_VERSION
    event: PublicStreamEventName
    session_id: str
    run_id: str
    at: str
    data: dict[str, Any] = Field(default_factory=dict)
