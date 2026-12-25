"""Protocol layer: request/response DTOs shared by API, runtime and service modules."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.protocol.image_validation import (
    HARD_MAX_IMAGE_COUNT,
    MAX_IMAGE_DIMENSION,
    MAX_IMAGE_NAME_CHARS,
    ImageMimeType,
    sanitize_image_name,
    validate_image_source,
)
from app.session.models import RunStatus


IntentType = Literal["search_nearby", "navigate", "search"]
ThinkingEffortType = Literal["none", "medium"]
ChatRoleType = Literal["user", "assistant", "tool"]
ProviderType = Literal["amap", "tomtom", "geoapify", "google", "none"]
ChatSessionStatusType = Literal["idle", "running", "completed", "failed"]
CoordSystemType = Literal["gcj02", "wgs84"]
GeoSourceType = Literal["catalog", "geocode", "client", "route"]
GeoPrecisionType = Literal["exact", "approx"]


class Location(BaseModel):
    """Client-side location DTO."""

    lng: float = Field(
        ...,
        ge=-180,
        le=180,
        allow_inf_nan=False,
        description="Longitude in WGS84 unless coord_system says otherwise.",
    )
    lat: float = Field(
        ...,
        ge=-90,
        le=90,
        allow_inf_nan=False,
        description="Latitude in WGS84 unless coord_system says otherwise.",
    )
    coord_system: CoordSystemType | None = None


class GeoPoint(BaseModel):
    """Public geo payload with explicit coordinate-system semantics."""

    lng: float = Field(..., ge=-180, le=180, allow_inf_nan=False)
    lat: float = Field(..., ge=-90, le=90, allow_inf_nan=False)
    coord_system: CoordSystemType = "gcj02"
    source: GeoSourceType = "route"
    precision: GeoPrecisionType = "approx"

    @model_validator(mode="before")
    @classmethod
    def _coerce_legacy_mapping(cls, raw: object) -> object:
        if not isinstance(raw, dict):
            return raw
        if raw.get("lng") is None or raw.get("lat") is None:
            return raw
        payload = dict(raw)
        payload.setdefault("coord_system", "gcj02")
        payload.setdefault("source", "route")
        payload.setdefault("precision", "approx")
        return payload


class ArcadeGeoDto(BaseModel):
    """Per-shop geo payload with GCJ02 and optional WGS84 coordinates."""

    gcj02: GeoPoint | None = None
    wgs84: GeoPoint | None = None
    source: GeoSourceType
    precision: GeoPrecisionType


class ClientLocationContext(BaseModel):
    """Browser geolocation plus optional reverse-geocoded region context."""

    lng: float = Field(..., ge=-180, le=180, allow_inf_nan=False, description="Longitude in WGS84.")
    lat: float = Field(..., ge=-90, le=90, allow_inf_nan=False, description="Latitude in WGS84.")
    accuracy_m: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
        description="Browser-reported accuracy in meters.",
    )
    country_code: str | None = Field(default=None, max_length=16)
    province: str | None = Field(default=None, max_length=128)
    city: str | None = Field(default=None, max_length=128)
    district: str | None = Field(default=None, max_length=128)
    township: str | None = Field(default=None, max_length=128)
    adcode: str | None = Field(default=None, max_length=32)
    formatted_address: str | None = Field(default=None, max_length=256)
    region_text: str | None = Field(default=None, max_length=256)


class ReverseGeocodeRequest(BaseModel):
    """Lookup request for browser coordinates."""

    lng: float = Field(..., ge=-180, le=180, allow_inf_nan=False, description="Longitude in WGS84.")
    lat: float = Field(..., ge=-90, le=90, allow_inf_nan=False, description="Latitude in WGS84.")
    accuracy_m: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
        description="Browser-reported accuracy in meters.",
    )


class ReverseGeocodeResponse(ClientLocationContext):
    """Reverse-geocode result returned to the browser."""

    resolved: bool = False


class ArcadeTitleSummaryDto(BaseModel):
    """Compact title item included in arcade list summaries."""

    title_name: str
    quantity: int | None = None


class ArcadeTitleDto(BaseModel):
    """Title machine item under a single shop."""

    id: int | None = None
    title_id: str | int | None = None
    title_name: str | None = None
    quantity: int | None = None
    version: str | None = None
    coin: str | int | float | None = None
    eacoin: str | int | float | None = None
    comment: str | None = None


class ArcadeOpeningHoursDto(BaseModel):
    """Opening interval for one weekday; ``close`` may be ``"+1 HH:MM"`` (next day)."""

    day: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    open: str
    close: str


class ArcadeShopSummaryDto(BaseModel):
    """Summary representation for listing/search APIs."""

    id: int
    source: str
    country_code: str | None = None
    name: str
    name_pinyin: str | None = None
    address: str | None = None
    transport: str | None = None
    province_code: str | None = None
    province_name: str | None = None
    city_code: str | None = None
    city_name: str | None = None
    county_code: str | None = None
    county_name: str | None = None
    status: int | str | None = None
    type: int | str | None = None
    pay_type: int | str | None = None
    locked: int | str | None = None
    ea_status: int | str | None = None
    price: str | int | float | None = None
    # Hours as numbers; fractions are minutes (23.5 = 23:30) and values past 24 run into the next day.
    start_time: int | float | str | None = None
    end_time: int | float | str | None = None
    fav_count: int | None = None
    updated_at: str | None = None
    arcade_count: int = 0
    titles: list[ArcadeTitleSummaryDto] = Field(default_factory=list)
    distance_m: int | None = None
    geo: ArcadeGeoDto | None = None


class ArcadeShopDetailDto(ArcadeShopSummaryDto):
    """Detailed shop payload including titles/raw optional metadata."""

    comment: str | None = None
    comment_html: str | None = None
    url: str | None = None
    opening_hours: list[ArcadeOpeningHoursDto] | None = None
    image_thumb: dict[str, Any] | None = None
    events: list[dict[str, Any]] = Field(default_factory=list)
    arcades: list[ArcadeTitleDto] = Field(default_factory=list)
    collab: bool | None = None
    raw: dict[str, Any] | None = None


class PagedArcadeResponse(BaseModel):
    """Paginated list response contract."""

    items: list[ArcadeShopSummaryDto]
    page: int
    page_size: int
    total: int
    total_pages: int


class CountryItemDto(BaseModel):
    """Standardized country/region item with localized names and shop count."""

    code: str
    name: str
    name_en: str | None = None
    count: int = 0


class RegionItemDto(BaseModel):
    """Standardized region item for province/city/county endpoints."""

    code: str
    name: str
    count: int | None = None


class RouteSummaryDto(BaseModel):
    """Route plan payload returned by navigation flow."""

    provider: ProviderType
    mode: str
    distance_m: int | None = None
    duration_s: int | None = None
    origin: GeoPoint | None = None
    destination: GeoPoint | None = None
    polyline: list[GeoPoint] = Field(default_factory=list)
    hint: str | None = None
    # `provider` is a route returned by an online navigation provider. The
    # fields remain for historical trace compatibility; the runtime no longer
    # emits straight-line estimates as RouteSummaryDto values.
    degraded: bool = False
    route_kind: str = "provider"

    @model_validator(mode="before")
    @classmethod
    def _coerce_legacy_route(cls, raw: object) -> object:
        if not isinstance(raw, dict):
            return raw
        payload = dict(raw)
        polyline = payload.get("polyline")
        if isinstance(polyline, list) and polyline:
            first = polyline[0]
            last = polyline[-1]
            payload.setdefault("origin", first)
            payload.setdefault("destination", last)
        return payload


class ChatImageInput(BaseModel):
    """One validated image attachment submitted with a chat request."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(..., min_length=1)
    name: str | None = Field(default=None, max_length=MAX_IMAGE_NAME_CHARS)
    mime_type: ImageMimeType | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    width: int | None = Field(default=None, ge=1, le=MAX_IMAGE_DIMENSION)
    height: int | None = Field(default=None, ge=1, le=MAX_IMAGE_DIMENSION)

    @model_validator(mode="after")
    def _validate_and_normalize(self) -> "ChatImageInput":
        normalized = validate_image_source(self.url, declared_mime=self.mime_type)
        self.url = normalized.url
        self.mime_type = normalized.mime_type
        self.size_bytes = normalized.size_bytes
        if normalized.is_base64:
            self.width = normalized.width
            self.height = normalized.height
        self.name = sanitize_image_name(self.name)
        return self


class ChatImageAttachmentDto(BaseModel):
    """Persisted image attachment projected back into session history responses."""

    id: str | None = None
    url: str = ""
    replay_url: str | None = None
    name: str | None = None
    mime_type: ImageMimeType | None = None
    size_bytes: int | None = None
    width: int | None = None
    height: int | None = None


class ChatRequest(BaseModel):
    """Chat entrypoint request accepted by the chat API and runtime."""

    session_id: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]{1,64}$"
    )
    client_id: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]{1,64}$"
    )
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
    # Session-level thinking mode for this and later turns; an omitted value
    # keeps the stored choice and defaults to "medium" for a new session.
    reasoning_effort: ThinkingEffortType | None = None

    @model_validator(mode="after")
    def _require_message_or_images(self) -> "ChatRequest":
        if not self.message.strip() and not self.images:
            raise ValueError("消息内容和图片附件不能同时为空。")
        return self


class ChatResponse(BaseModel):
    """Chat entrypoint response DTO."""

    session_id: str
    run_id: str | None = None
    intent: IntentType
    reply: str
    shops: list[ArcadeShopSummaryDto] = Field(default_factory=list)
    route: RouteSummaryDto | None = None


class ChatSessionDispatchDto(BaseModel):
    """Accepted async chat dispatch response."""

    session_id: str
    run_id: str
    status: ChatSessionStatusType


class ChatRunDto(BaseModel):
    """Management state of a session's current or latest run."""

    run_id: str
    status: RunStatus


class ChatTurnMapArtifactsDto(BaseModel):
    """Map content archived alongside one assistant response."""

    shops: list[ArcadeShopSummaryDto] = Field(default_factory=list)
    route: RouteSummaryDto | None = None
    client_location: ClientLocationContext | None = None
    destination: ArcadeShopSummaryDto | None = None
    view_payload: dict[str, Any] | None = None


class ChatToolStepDto(BaseModel):
    """One tool call of a round. Carries no arguments or results."""

    kind: Literal["tool"] = "tool"
    call_id: str | None = None
    name: str
    agent: str | None = None
    status: Literal["completed", "failed"]
    created_at: str


class ChatTextStepDto(BaseModel):
    """Text the main agent wrote before calling tools (an intermediate reply)."""

    kind: Literal["text"] = "text"
    agent: str | None = None
    content: str
    created_at: str


class ChatCompactionStepDto(BaseModel):
    """One silent memory compaction call. Carries no prompt or summary text."""

    kind: Literal["compaction"] = "compaction"
    compaction_id: str | None = None
    agent: str | None = None
    status: Literal["completed", "failed"]
    created_at: str


ChatTurnStepDto = Annotated[
    ChatToolStepDto | ChatTextStepDto | ChatCompactionStepDto,
    Field(discriminator="kind"),
]


class ChatHistoryTurnDto(BaseModel):
    """Persisted chat history turn for one session.

    ``steps`` is only filled on user turns: the process of the round that this
    message started, in the order it happened.
    """

    role: ChatRoleType
    content: str
    images: list[ChatImageAttachmentDto] = Field(default_factory=list)
    name: str | None = None
    call_id: str | None = None
    map_artifacts: ChatTurnMapArtifactsDto | None = None
    steps: list[ChatTurnStepDto] = Field(default_factory=list)
    created_at: str


class ChatSessionArtifactShopDto(BaseModel):
    """Arcade name/pinyin kept on a session summary for history search."""

    name: str
    name_pinyin: str | None = None


class ChatSessionSummaryDto(BaseModel):
    """Session summary card shown in sidebar/history list."""

    session_id: str
    title: str
    preview: str | None = None
    intent: IntentType
    status: ChatSessionStatusType
    turn_count: int
    # Arcade names/pinyin from the session's map artifacts; the client matches
    # them alongside title/preview (including pinyin queries).
    artifact_shops: list[ChatSessionArtifactShopDto] = Field(default_factory=list)
    created_at: str
    updated_at: str
    # Server-side pin state; the frontend sorts pinned sessions first, newest
    # pin on top. `None` means not pinned.
    pinned_at: str | None = None


class ChatSessionDetailDto(BaseModel):
    """Full session payload used to restore message history in UI."""

    session_id: str
    intent: IntentType
    active_subagent: str
    status: ChatSessionStatusType
    current_run: ChatRunDto | None = None
    last_error: str | None = None
    reply: str | None = None
    shops: list[ArcadeShopSummaryDto] = Field(default_factory=list)
    route: RouteSummaryDto | None = None
    client_location: ClientLocationContext | None = None
    destination: ArcadeShopSummaryDto | None = None
    view_payload: dict[str, Any] | None = None
    # Restored thinking mode of the session ("medium" when never selected).
    reasoning_effort: ThinkingEffortType = "medium"
    turn_count: int
    created_at: str
    updated_at: str
    turns: list[ChatHistoryTurnDto] = Field(default_factory=list)


class ChatSessionUsageDto(BaseModel):
    """Cumulative token and cache statistics recorded across a session."""

    calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cache_hit_rate: float | None = Field(default=None, ge=0.0, le=1.0)


class ChatSessionExportDto(BaseModel):
    """Portable JSON snapshot of one owned session's visible history."""

    format_version: Literal[1] = 1
    exported_at: str
    title: str
    usage: ChatSessionUsageDto | None = None
    session: ChatSessionDetailDto
