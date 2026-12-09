"""DeepSeek speech-to-text client (OpenAI-style ASR HTTP endpoint)."""

from __future__ import annotations

from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class AsrConfig:
    """Runtime config for the DeepSeek ASR endpoint."""

    api_key: str
    base_url: str
    timeout_seconds: float


@dataclass(frozen=True)
class AsrResult:
    text: str
    duration_ms: int | None = None
    request_id: str | None = None


class AsrServiceError(Exception):
    """An ASR failure already translated into an HTTP status and user copy."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class DeepSeekAsrClient:
    """Send one complete audio file and return the complete transcript.

    The provider does not stream: every request contains one WAV/Ogg upload.
    Tests inject an ``httpx.MockTransport`` through ``transport``.
    """

    def __init__(
        self,
        config: AsrConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._transport = transport

    @property
    def enabled(self) -> bool:
        return bool(self._config.api_key.strip())

    @property
    def endpoint(self) -> str:
        base = self._config.base_url.rstrip("/")
        if base.endswith("/tools/asr"):
            return base
        if base.endswith("/v1"):
            return f"{base}/tools/asr"
        return f"{base}/v1/tools/asr"

    async def transcribe(self, audio: bytes, *, content_type: str) -> AsrResult:
        if not self.enabled:
            raise AsrServiceError(503, "语音识别服务未配置，请联系管理员。")

        suffix = "ogg" if content_type == "audio/ogg" else "wav"
        try:
            async with httpx.AsyncClient(
                timeout=self._config.timeout_seconds,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    self.endpoint,
                    headers={"Authorization": f"Bearer {self._config.api_key}"},
                    files={"file": (f"speech.{suffix}", audio, content_type)},
                )
        except httpx.TimeoutException as exc:
            raise AsrServiceError(504, "语音识别超时，请重新录制后重试。") from exc
        except httpx.HTTPError as exc:
            raise AsrServiceError(502, "语音识别服务连接失败，请稍后重试。") from exc

        if not 200 <= response.status_code < 300:
            raise _upstream_error(response.status_code)

        try:
            payload = response.json()
        except ValueError as exc:
            raise AsrServiceError(502, "语音识别服务返回异常，请稍后重试。") from exc
        text = payload.get("text") if isinstance(payload, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise AsrServiceError(422, "没有识别到语音内容，请靠近麦克风重新说一次。")

        raw_duration = payload.get("duration_ms")
        duration_ms = raw_duration if isinstance(raw_duration, int) else None
        raw_request_id = payload.get("request_id")
        request_id = raw_request_id if isinstance(raw_request_id, str) else None
        return AsrResult(
            text=text.strip(),
            duration_ms=duration_ms,
            request_id=request_id,
        )


def _upstream_error(status_code: int) -> AsrServiceError:
    if status_code in {401, 403}:
        return AsrServiceError(502, "语音识别服务认证失败，请联系管理员检查配置。")
    if status_code == 400:
        return AsrServiceError(400, "音频格式不受支持，请重新录制后重试。")
    if status_code == 413:
        return AsrServiceError(413, "录音文件过大，请缩短后重试。")
    if status_code == 429:
        return AsrServiceError(429, "语音识别请求过于频繁，请稍后重试。")
    if status_code == 503:
        return AsrServiceError(503, "语音识别服务繁忙，请稍后重试。")
    if status_code == 504:
        return AsrServiceError(504, "语音识别超时，请重新录制后重试。")
    return AsrServiceError(502, "语音识别服务暂时不可用，请稍后重试。")
