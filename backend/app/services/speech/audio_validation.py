"""Validate and normalize audio uploads before forwarding them to ASR."""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass

import av

# DeepSeek ASR accepts 16-bit PCM WAV at these sample rates.
WAV_SAMPLE_RATES = frozenset({8000, 16000, 22050, 24000, 32000, 44100, 48000})
_MIN_WAV_HEADER_BYTES = 12
_MAX_WAV_CHUNKS = 64

# Browser recordings are transcoded to the provider-friendly canonical format.
_ASR_SAMPLE_RATE = 16_000
_ASR_SAMPLE_WIDTH = 2
# Container/codec padding can add a few milliseconds around the duration limit.
_TRANSCODE_DURATION_TOLERANCE_SECONDS = 0.5


class AudioValidationError(ValueError):
    """Raised when an upload is not one of the accepted audio formats."""


@dataclass(frozen=True)
class ValidatedAudio:
    content_type: str
    duration_seconds: float


@dataclass(frozen=True)
class PreparedAudio:
    """A WAV payload ready for the ASR provider."""

    data: bytes
    content_type: str
    duration_seconds: float


def prepare_audio(data: bytes, *, max_duration_seconds: float) -> PreparedAudio:
    """Accept a PCM WAV or transcode a browser recording (WebM/Opus, MP4/AAC).

    WAV uploads keep the strict header checks and pass through unchanged. Other
    containers are decoded with FFmpeg, downmixed to mono 16 kHz s16, and written
    back as WAV so the ASR client only ever forwards a validated format.
    """
    if not data:
        raise AudioValidationError("录音内容为空，请重新录制。")
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        validated = _validate_wav(data, max_duration_seconds=max_duration_seconds)
        return PreparedAudio(
            data=data,
            content_type=validated.content_type,
            duration_seconds=validated.duration_seconds,
        )
    return _transcode_to_wav(data, max_duration_seconds=max_duration_seconds)


def validate_audio(data: bytes, *, max_duration_seconds: float) -> ValidatedAudio:
    """Validate a 16-bit PCM WAV payload and enforce its duration.

    Non-WAV recordings are handled by prepare_audio; this function stays the
    strict WAV fast path and rejects everything else.
    """
    if not data:
        raise AudioValidationError("录音内容为空，请重新录制。")
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return _validate_wav(data, max_duration_seconds=max_duration_seconds)
    raise AudioValidationError(
        "音频格式不受支持，仅支持 16 位 PCM WAV，请重新录制。"
    )


def _validate_wav(data: bytes, *, max_duration_seconds: float) -> ValidatedAudio:
    if len(data) < _MIN_WAV_HEADER_BYTES:
        raise AudioValidationError("音频文件不完整，请重新录制。")

    fmt: tuple[int, int, int, int, int, int] | None = None
    data_size: int | None = None
    chunk_count = 0
    offset = 12
    while offset + 8 <= len(data):
        chunk_count += 1
        if chunk_count > _MAX_WAV_CHUNKS:
            raise AudioValidationError("音频文件包含过多数据块，请重新录制。")
        chunk_id = data[offset : offset + 4]
        chunk_size = int.from_bytes(data[offset + 4 : offset + 8], "little")
        body_start = offset + 8
        if chunk_size > len(data) - body_start:
            raise AudioValidationError("音频文件不完整，请重新录制。")
        body_end = body_start + chunk_size
        # Chunks are word-aligned; an odd payload has one padding byte.
        padded_end = body_end + (chunk_size & 1)
        if padded_end > len(data):
            raise AudioValidationError("音频文件不完整，请重新录制。")
        if chunk_id == b"fmt ":
            if fmt is not None:
                raise AudioValidationError("音频文件包含重复格式块，请重新录制。")
            if chunk_size < 16:
                raise AudioValidationError("音频文件不完整，请重新录制。")
            values = data[body_start : body_start + 16]
            fmt = (
                int.from_bytes(values[0:2], "little"),  # audio format
                int.from_bytes(values[2:4], "little"),  # channels
                int.from_bytes(values[4:8], "little"),  # sample rate
                int.from_bytes(values[8:12], "little"),  # byte rate
                int.from_bytes(values[12:14], "little"),  # block align
                int.from_bytes(values[14:16], "little"),  # bits per sample
            )
        elif chunk_id == b"data":
            if data_size is not None:
                raise AudioValidationError("音频文件包含重复数据块，请重新录制。")
            # Canonical WAV: the sample payload runs to EOF. Rejecting trailing
            # chunks removes reader disagreement about which data block counts.
            if body_end != len(data) and padded_end != len(data):
                raise AudioValidationError("音频数据块后存在多余内容，请重新录制。")
            data_size = chunk_size
        offset = padded_end

    if offset != len(data):
        raise AudioValidationError("音频文件不完整，请重新录制。")
    if fmt is None or data_size is None:
        raise AudioValidationError("音频文件不完整，请重新录制。")

    audio_format, channels, sample_rate, byte_rate, block_align, bits = fmt
    if audio_format != 1 or bits != 16 or channels not in {1, 2}:
        raise AudioValidationError("仅支持 16 位 PCM WAV 音频，请重新录制。")
    if sample_rate not in WAV_SAMPLE_RATES:
        raise AudioValidationError("音频采样率不受支持，请重新录制。")

    expected_block_align = channels * 2
    expected_byte_rate = sample_rate * expected_block_align
    if block_align != expected_block_align or byte_rate != expected_byte_rate:
        raise AudioValidationError("音频参数异常，请重新录制。")
    if data_size == 0 or data_size % expected_block_align != 0:
        raise AudioValidationError("音频文件不完整，请重新录制。")

    duration_seconds = data_size / expected_byte_rate
    if duration_seconds > max_duration_seconds:
        raise AudioValidationError(
            f"录音超过 {int(max_duration_seconds)} 秒，请缩短后重试。"
        )
    return ValidatedAudio(
        content_type="audio/wav",
        duration_seconds=round(duration_seconds, 3),
    )


def _transcode_to_wav(data: bytes, *, max_duration_seconds: float) -> PreparedAudio:
    """Decode a browser recording and emit canonical 16 kHz mono s16 WAV.

    Duration is measured from decoded samples, not container metadata, so a
    forged header cannot hide an overlong payload.
    """
    max_samples = max(1, int(max_duration_seconds * _ASR_SAMPLE_RATE))
    tolerated_samples = max_samples + int(
        _TRANSCODE_DURATION_TOLERANCE_SECONDS * _ASR_SAMPLE_RATE
    )
    try:
        container = av.open(io.BytesIO(data), mode="r")
    except Exception as exc:
        raise AudioValidationError(
            "音频格式不受支持或文件已损坏，请重新录制。"
        ) from exc
    try:
        audio_stream = next(
            (stream for stream in container.streams if stream.type == "audio"),
            None,
        )
        if audio_stream is None:
            raise AudioValidationError("音频文件中没有可用的音轨，请重新录制。")
        resampler = av.AudioResampler(
            format="s16",
            layout="mono",
            rate=_ASR_SAMPLE_RATE,
        )
        output = io.BytesIO()
        total_samples = 0
        with wave.open(output, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(_ASR_SAMPLE_WIDTH)
            wav_file.setframerate(_ASR_SAMPLE_RATE)

            def append_frame(frame: av.AudioFrame) -> None:
                nonlocal total_samples
                payload = bytes(frame.planes[0])[
                    : frame.samples * _ASR_SAMPLE_WIDTH
                ]
                total_samples += len(payload) // _ASR_SAMPLE_WIDTH
                if total_samples > tolerated_samples:
                    raise AudioValidationError(
                        f"录音超过 {int(max_duration_seconds)} 秒，请缩短后重试。"
                    )
                wav_file.writeframes(payload)

            for frame in container.decode(audio_stream):
                for resampled in resampler.resample(frame):
                    append_frame(resampled)
            for resampled in resampler.resample(None):
                append_frame(resampled)

        if total_samples == 0:
            raise AudioValidationError("没有采集到音频，请重新录制。")
        return PreparedAudio(
            data=output.getvalue(),
            content_type="audio/wav",
            duration_seconds=round(total_samples / _ASR_SAMPLE_RATE, 3),
        )
    except AudioValidationError:
        raise
    except Exception as exc:
        raise AudioValidationError(
            "音频文件无法解析，请重新录制。"
        ) from exc
    finally:
        container.close()
