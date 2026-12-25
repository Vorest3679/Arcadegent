"""Validation and normalization helpers for chat image inputs (Base64 and HTTPS URL)."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Sequence
from dataclasses import dataclass
import io
import ipaddress
import math
import re
from typing import Literal, Protocol
from urllib.parse import urlsplit

import av

ImageMimeType = Literal["image/png", "image/jpeg", "image/webp", "image/gif"]

ALLOWED_IMAGE_MIME_TYPES: tuple[ImageMimeType, ...] = (
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
)
_ALLOWED_MIME_SET: frozenset[str] = frozenset(ALLOWED_IMAGE_MIME_TYPES)

DEFAULT_IMAGE_MAX_COUNT = 4
DEFAULT_IMAGE_MAX_BYTES = 4 * 1024 * 1024
DEFAULT_IMAGE_MAX_TOTAL_BYTES = 12 * 1024 * 1024
HARD_MAX_IMAGE_COUNT = 10
HARD_MAX_IMAGE_BYTES = 20 * 1024 * 1024
HARD_MAX_IMAGE_TOTAL_BYTES = 40 * 1024 * 1024
MAX_IMAGE_URL_CHARS = 2048
MAX_IMAGE_NAME_CHARS = 128
MAX_IMAGE_DIMENSION = 16384
MAX_IMAGE_PIXELS = 64_000_000
# 1080p bounding box (orientation-agnostic: 1920x1080 landscape or 1080x1920 portrait).
DEFAULT_IMAGE_MAX_LONG_EDGE_PX = 1920
DEFAULT_IMAGE_MAX_SHORT_EDGE_PX = 1080
_WEBP_ENCODE_QUALITY = 85

_EXPECTED_CONTAINER_FORMATS: dict[ImageMimeType, frozenset[str]] = {
    "image/png": frozenset({"png_pipe", "image2"}),
    "image/jpeg": frozenset({"jpeg_pipe", "mjpeg", "image2"}),
    "image/webp": frozenset({"webp_pipe", "image2"}),
    "image/gif": frozenset({"gif"}),
}

_DATA_URL_RE = re.compile(
    r"^data:(?P<mime>image/[A-Za-z0-9.+-]+);base64,(?P<data>.+)$",
    re.IGNORECASE | re.DOTALL,
)
_CONTROL_OR_SPACE_RE = re.compile(r"[\x00-\x1f\x7f\s]")
_UNSAFE_NAME_CHARS_RE = re.compile(r"[\x00-\x1f\x7f/\\]+")
_BLOCKED_HOST_SUFFIXES: tuple[str, ...] = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
)


class ImageValidationError(ValueError):
    """Structured validation error raised for malformed or disallowed image inputs."""

    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class NormalizedImageSource:
    """Validated image source metadata returned by :func:`validate_image_source`."""

    url: str
    mime_type: ImageMimeType | None
    size_bytes: int | None
    is_base64: bool
    width: int | None = None
    height: int | None = None


class ImageLimitCandidate(Protocol):
    """Minimal protocol for enforcing batch count and byte-size limits."""

    url: str
    size_bytes: int | None


def detect_image_mime(payload: bytes) -> ImageMimeType | None:
    """Inspect magic bytes of a decoded raster image payload."""
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if payload.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if payload.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
        return "image/webp"
    return None


def sanitize_image_name(raw: str | None) -> str | None:
    """Strip control characters and path separators from an optional attachment filename."""
    if raw is None:
        return None
    cleaned = _UNSAFE_NAME_CHARS_RE.sub(" ", raw).strip()
    if not cleaned:
        return None
    return cleaned[:MAX_IMAGE_NAME_CHARS]


def _is_blocked_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        mapped = ip.ipv4_mapped
        if (
            not mapped.is_global
            or mapped.is_private
            or mapped.is_loopback
            or mapped.is_link_local
            or mapped.is_multicast
            or mapped.is_reserved
            or mapped.is_unspecified
        ):
            return True
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_https_image_url(raw_url: str) -> str:
    """Validate an external HTTPS image URL without making any network request."""
    url = raw_url.strip()
    if not url:
        raise ImageValidationError("invalid_image_url", "图片链接不能为空。")
    if len(url) > MAX_IMAGE_URL_CHARS:
        raise ImageValidationError("image_url_too_long", "图片链接过长，请缩短后重试。")
    if _CONTROL_OR_SPACE_RE.search(url):
        raise ImageValidationError("invalid_image_url", "图片链接包含非法空白或控制字符。")

    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise ImageValidationError("invalid_image_url_scheme", "外部图片链接仅支持 https:// 协议。")
    if parsed.username is not None or parsed.password is not None:
        raise ImageValidationError("invalid_image_url", "图片链接不允许包含认证凭据。")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ImageValidationError("invalid_image_url", "图片链接端口格式无效。") from exc

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ImageValidationError("invalid_image_url", "图片链接缺少有效主机名。")
    if host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise ImageValidationError("blocked_image_host", "不支持访问本地或内网图片链接。")
    if _is_blocked_ip(host):
        raise ImageValidationError("blocked_image_host", "不支持访问内网或保留地址的图片链接。")
    # Reject single-label internal hostnames (e.g. "metadata", "intranet") unless it is a valid global IP.
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if "." not in host:
            raise ImageValidationError("blocked_image_host", "图片链接必须使用公网域名。")
    return url


def _frame_has_alpha(frame: av.VideoFrame) -> bool:
    fmt_name = (frame.format.name or "").lower()
    if fmt_name == "pal8" or fmt_name.startswith("ya"):
        return True
    return len(frame.format.components) >= 4


def _encode_resized_webp(
    frame: av.VideoFrame,
    *,
    target_width: int,
    target_height: int,
    quality: int = _WEBP_ENCODE_QUALITY,
) -> bytes:
    """Proportionally resize a decoded video frame and encode it as WebP."""
    pix_fmt = "yuva420p" if _frame_has_alpha(frame) else "yuv420p"
    scaled = frame.reformat(width=target_width, height=target_height, format=pix_fmt)
    out_buf = io.BytesIO()
    with av.open(out_buf, mode="w", format="webp") as out_container:
        stream = out_container.add_stream("libwebp", rate=1)
        stream.width = target_width
        stream.height = target_height
        stream.pix_fmt = pix_fmt
        stream.options = {"quality": str(quality)}
        for packet in stream.encode(scaled):
            out_container.mux(packet)
        for packet in stream.encode(None):
            out_container.mux(packet)
    encoded = out_buf.getvalue()
    if not encoded or detect_image_mime(encoded) != "image/webp":
        raise ImageValidationError("corrupted_image", "图片缩放编码失败，请重试。")
    return encoded


def _fit_1080p_dimensions(
    width: int,
    height: int,
    *,
    max_long_edge_px: int,
    max_short_edge_px: int,
) -> tuple[int, int] | None:
    """Return proportionally scaled dimensions to fit within the 1080p box, or None if already within bounds."""
    if max_long_edge_px <= 0 or max_short_edge_px <= 0:
        return None
    long_edge = max(width, height)
    short_edge = min(width, height)
    if long_edge <= max_long_edge_px and short_edge <= max_short_edge_px:
        return None
    scale = min(max_long_edge_px / long_edge, max_short_edge_px / short_edge)
    return max(1, round(width * scale)), max(1, round(height * scale))


def decode_and_normalize_image(
    payload: bytes,
    *,
    expected_mime: ImageMimeType,
    max_long_edge_px: int = DEFAULT_IMAGE_MAX_LONG_EDGE_PX,
    max_short_edge_px: int = DEFAULT_IMAGE_MAX_SHORT_EDGE_PX,
) -> tuple[int, int, bytes, ImageMimeType]:
    """Decode the first frame, verify format/dimensions, and downscale >1080p static images to WebP."""
    allowed_formats = _EXPECTED_CONTAINER_FORMATS[expected_mime]
    try:
        with av.open(io.BytesIO(payload)) as container:
            fmt_names = {part.strip().lower() for part in (container.format.name or "").split(",") if part.strip()}
            if not fmt_names.intersection(allowed_formats):
                raise ImageValidationError(
                    "image_mime_mismatch",
                    "图片内容与声明的类型不一致，或不是受支持的图片格式。",
                )
            if not container.streams.video:
                raise ImageValidationError(
                    "corrupted_image",
                    "图片文件已损坏或无法解析，请重新选择图片。",
                )
            stream = container.streams.video[0]
            # Check container header dimensions before allocating decoded frame buffers.
            if stream.width and stream.height:
                if (
                    stream.width > MAX_IMAGE_DIMENSION
                    or stream.height > MAX_IMAGE_DIMENSION
                    or stream.width * stream.height > MAX_IMAGE_PIXELS
                ):
                    raise ImageValidationError(
                        "image_dimensions_too_large",
                        "图片分辨率超过限制，请缩放后重试。",
                    )
            frame = next(container.decode(video=0))
            width, height = int(frame.width), int(frame.height)
            if (
                width <= 0
                or height <= 0
                or width > MAX_IMAGE_DIMENSION
                or height > MAX_IMAGE_DIMENSION
                or width * height > MAX_IMAGE_PIXELS
            ):
                raise ImageValidationError(
                    "image_dimensions_too_large",
                    "图片分辨率无效或超过限制，请缩放后重试。",
                )

            # Downscale static images exceeding 1080p proportionally to WebP so
            # model inputs and persisted sessions stay crisp yet compact. Keep GIFs intact.
            if expected_mime != "image/gif":
                target = _fit_1080p_dimensions(
                    width,
                    height,
                    max_long_edge_px=max_long_edge_px,
                    max_short_edge_px=max_short_edge_px,
                )
                if target is not None:
                    target_w, target_h = target
                    webp_bytes = _encode_resized_webp(
                        frame,
                        target_width=target_w,
                        target_height=target_h,
                    )
                    return target_w, target_h, webp_bytes, "image/webp"
            return width, height, payload, expected_mime
    except ImageValidationError:
        raise
    except (av.error.FFmpegError, StopIteration, ValueError, RuntimeError, OSError) as exc:
        raise ImageValidationError(
            "corrupted_image",
            "图片文件已损坏或无法解析，请重新选择图片。",
        ) from exc


def validate_base64_image_url(
    raw_url: str,
    *,
    max_bytes: int = HARD_MAX_IMAGE_BYTES,
    declared_mime: ImageMimeType | None = None,
    max_long_edge_px: int = DEFAULT_IMAGE_MAX_LONG_EDGE_PX,
    max_short_edge_px: int = DEFAULT_IMAGE_MAX_SHORT_EDGE_PX,
) -> NormalizedImageSource:
    """Validate a Base64 Data URL against MIME allowlist, size limit, magic bytes, and full decoding."""
    trimmed = raw_url.strip()
    match = _DATA_URL_RE.match(trimmed)
    if match is None:
        raise ImageValidationError(
            "invalid_image_data_url",
            "Base64 图片格式无效，请使用 data:image/(png|jpeg|webp|gif);base64,... 格式。",
        )
    url_mime = match.group("mime").lower()
    if url_mime not in _ALLOWED_MIME_SET:
        raise ImageValidationError(
            "unsupported_image_type",
            "仅支持 PNG、JPEG、WebP、GIF 格式的图片。",
        )
    if declared_mime is not None and declared_mime != url_mime:
        raise ImageValidationError(
            "image_mime_mismatch",
            "图片 mime_type 字段与 Data URL 类型不一致。",
        )

    compact_b64 = re.sub(r"\s+", "", match.group("data"))
    if not compact_b64:
        raise ImageValidationError("invalid_image_data_url", "图片内容不能为空。")
    # Guard before decoding so an oversized string cannot consume excess memory.
    max_b64_chars = math.ceil(max_bytes / 3) * 4 + 4
    if len(compact_b64) > max_b64_chars:
        raise ImageValidationError(
            "image_too_large",
            "单张图片体积超过限制，请压缩后重试。",
            status_code=413,
        )

    try:
        decoded = base64.b64decode(compact_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImageValidationError("invalid_image_base64", "图片 Base64 编码无效。") from exc

    size_bytes = len(decoded)
    if size_bytes == 0:
        raise ImageValidationError("invalid_image_data_url", "图片内容不能为空。")
    if size_bytes > max_bytes:
        raise ImageValidationError(
            "image_too_large",
            "单张图片体积超过限制，请压缩后重试。",
            status_code=413,
        )

    detected_mime = detect_image_mime(decoded)
    if detected_mime is None or detected_mime != url_mime:
        raise ImageValidationError(
            "image_mime_mismatch",
            "图片内容与声明的类型不一致，或不是受支持的图片格式。",
        )

    width, height, final_bytes, final_mime = decode_and_normalize_image(
        decoded,
        expected_mime=detected_mime,
        max_long_edge_px=max_long_edge_px,
        max_short_edge_px=max_short_edge_px,
    )
    final_b64 = compact_b64 if final_bytes is decoded else base64.b64encode(final_bytes).decode("ascii")
    canonical_url = f"data:{final_mime};base64,{final_b64}"
    return NormalizedImageSource(
        url=canonical_url,
        mime_type=final_mime,
        size_bytes=len(final_bytes),
        is_base64=True,
        width=width,
        height=height,
    )


def validate_image_source(
    raw_url: str,
    *,
    declared_mime: ImageMimeType | None = None,
    max_bytes: int = HARD_MAX_IMAGE_BYTES,
    max_long_edge_px: int = DEFAULT_IMAGE_MAX_LONG_EDGE_PX,
    max_short_edge_px: int = DEFAULT_IMAGE_MAX_SHORT_EDGE_PX,
) -> NormalizedImageSource:
    """Validate either a Base64 Data URL or an external HTTPS image URL."""
    trimmed = raw_url.strip()
    if trimmed.lower().startswith("data:"):
        return validate_base64_image_url(
            trimmed,
            max_bytes=max_bytes,
            declared_mime=declared_mime,
            max_long_edge_px=max_long_edge_px,
            max_short_edge_px=max_short_edge_px,
        )
    if trimmed.lower().startswith("https://"):
        safe_url = validate_https_image_url(trimmed)
        return NormalizedImageSource(
            url=safe_url,
            mime_type=declared_mime,
            size_bytes=None,
            is_base64=False,
        )
    raise ImageValidationError(
        "invalid_image_url",
        "图片仅支持 Base64 Data URL 或 https:// 外部链接。",
    )


def validate_image_limits(
    images: Sequence[ImageLimitCandidate],
    *,
    max_count: int,
    max_bytes: int,
    max_total_bytes: int,
) -> None:
    """Enforce configured per-request image count and decoded byte budgets."""
    if not images:
        return
    if len(images) > max_count:
        raise ImageValidationError(
            "too_many_images",
            f"单次最多上传 {max_count} 张图片。",
            status_code=422,
        )
    total_bytes = 0
    for image in images:
        size = image.size_bytes
        if size is None:
            continue
        if size > max_bytes:
            limit_mb = max_bytes / (1024 * 1024)
            raise ImageValidationError(
                "image_too_large",
                f"单张图片不能超过 {limit_mb:g} MB，请压缩后重试。",
                status_code=413,
            )
        total_bytes += size
    if total_bytes > max_total_bytes:
        total_mb = max_total_bytes / (1024 * 1024)
        raise ImageValidationError(
            "images_total_too_large",
            f"图片总大小不能超过 {total_mb:g} MB，请减少图片或压缩后重试。",
            status_code=413,
        )


def compute_chat_body_limit_bytes(
    *,
    base_body_bytes: int,
    image_max_total_bytes: int,
) -> int:
    """Compute a bounded JSON body ceiling that fits Base64-encoded image budgets."""
    encoded_image_budget = math.ceil(image_max_total_bytes * 4 / 3)
    return base_body_bytes + encoded_image_budget + 64 * 1024
