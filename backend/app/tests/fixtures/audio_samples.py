"""Synthetic audio fixtures for speech tests (no real user recordings)."""

from __future__ import annotations

import array
import io
import math

import av


def _tone(seconds: float, sample_rate: int) -> array.array:
    total = max(1, int(seconds * sample_rate))
    return array.array(
        "h",
        (
            int(6000 * math.sin(2 * math.pi * 440 * index / sample_rate))
            for index in range(total)
        ),
    )


def _encode(seconds: float, *, container_format: str, codec: str) -> bytes:
    sample_rate = 48_000
    # AAC only accepts planar float input; Opus takes interleaved s16.
    codec_format = "fltp" if codec == "aac" else "s16"
    raw = io.BytesIO()
    container = av.open(raw, mode="w", format=container_format)
    try:
        stream = container.add_stream(codec, rate=sample_rate)
        stream.layout = "mono"
        stream.format = codec_format
        frame = av.AudioFrame(
            format="s16",
            layout="mono",
            samples=int(seconds * sample_rate),
        )
        frame.sample_rate = sample_rate
        frame.planes[0].update(_tone(seconds, sample_rate).tobytes())
        resampler = av.AudioResampler(
            format=codec_format,
            layout="mono",
            rate=sample_rate,
        )
        for encoded_frame in resampler.resample(frame):
            for packet in stream.encode(encoded_frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    finally:
        container.close()
    return raw.getvalue()


def make_webm(seconds: float = 1.0) -> bytes:
    """One channel of 440 Hz tone in WebM/Opus, like Chromium MediaRecorder."""
    return _encode(seconds, container_format="webm", codec="libopus")


def make_mp4(seconds: float = 1.0) -> bytes:
    """One channel of 440 Hz tone in MP4/AAC, like Safari MediaRecorder."""
    return _encode(seconds, container_format="mp4", codec="aac")
