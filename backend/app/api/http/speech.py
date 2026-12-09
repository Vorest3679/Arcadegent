"""HTTP API layer: speech-to-text input backed by the DeepSeek ASR endpoint."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from ipaddress import ip_address
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.api.deps import get_container
from app.core.container import AppContainer
from app.infra.observability.logger import get_logger, log_ref
from app.protocol.speech_dto import SpeechConfigDto, SpeechTranscriptionDto
from app.services.speech.asr_client import AsrServiceError
from app.services.speech.audio_validation import AudioValidationError, prepare_audio
from app.services.speech.rate_limit import SpeechRateLimitExceeded

# Multipart boundaries and fields add a few hundred bytes; keep a small margin
# for them while still rejecting oversized bodies before multipart parsing.
SPEECH_MULTIPART_OVERHEAD_BYTES = 16 * 1024


class _SpeechRoute(APIRoute):
    """Reject an oversized declared upload before Starlette parses multipart.

    FastAPI parses multipart before the endpoint runs, so the size check lives
    in the route handler wrapper rather than in a global app middleware.
    """

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def guarded_handler(request: Request) -> Response:
            if request.method == "POST":
                raw_length = request.headers.get("content-length")
                if raw_length is not None:
                    try:
                        declared_length = int(raw_length)
                    except ValueError:
                        declared_length = -1
                    max_bytes = request.app.state.container.settings.asr_max_audio_bytes
                    if (
                        declared_length < 0
                        or declared_length > max_bytes + SPEECH_MULTIPART_OVERHEAD_BYTES
                    ):
                        return JSONResponse(
                            status_code=413,
                            content={"detail": "录音文件过大，请缩短后重试。"},
                        )
            return await handler(request)

        return guarded_handler


router = APIRouter(prefix="/api", tags=["speech"], route_class=_SpeechRoute)
logger = get_logger(__name__)


def _source_ip(request: Request) -> str:
    if request.client is None:
        raise HTTPException(status_code=400, detail="无法确定请求来源 IP")
    source_ip = request.client.host
    try:
        address = ip_address(source_ip)
        return str(getattr(address, "ipv4_mapped", None) or address)
    except ValueError:
        # ASGI test transports and Unix sockets may use a non-IP peer name.
        return source_ip


@router.get("/speech/config", response_model=SpeechConfigDto)
def get_speech_config(container: AppContainer = Depends(get_container)) -> SpeechConfigDto:
    """Tell the browser whether voice input is available."""
    return SpeechConfigDto(
        enabled=container.speech_asr.enabled,
        max_duration_seconds=container.settings.asr_max_duration_seconds,
        max_audio_bytes=container.settings.asr_max_audio_bytes,
    )


@router.post("/speech/transcriptions", response_model=SpeechTranscriptionDto)
async def transcribe_speech(
    request: Request,
    file: Annotated[UploadFile, File(description="16-bit PCM WAV audio")],
    container: AppContainer = Depends(get_container),
) -> SpeechTranscriptionDto:
    """Forward one recorded clip to the provider and return its transcript.

    Audio stays in memory for the duration of the request and is never stored.
    """
    if not container.speech_asr.enabled:
        raise HTTPException(status_code=503, detail="语音识别服务未配置，请联系管理员。")

    client_ip = _source_ip(request)
    try:
        container.speech_rate_limiter.acquire(client_ip=client_ip)
    except SpeechRateLimitExceeded as exc:
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc

    max_bytes = container.settings.asr_max_audio_bytes
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(status_code=413, detail="录音文件过大，请缩短后重试。")
    payload = await file.read(max_bytes + 1)
    if len(payload) > max_bytes:
        raise HTTPException(status_code=413, detail="录音文件过大，请缩短后重试。")

    try:
        audio = prepare_audio(
            payload,
            max_duration_seconds=container.settings.asr_max_duration_seconds,
        )
    except AudioValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        result = await container.speech_asr.transcribe(
            audio.data, content_type=audio.content_type
        )
    except AsrServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    logger.info(
        "api.speech.transcribed bytes=%s source_bytes=%s duration_ms=%s request_ref=%s",
        len(audio.data),
        len(payload),
        result.duration_ms,
        log_ref(result.request_id),
    )
    return SpeechTranscriptionDto(text=result.text, duration_ms=result.duration_ms)
