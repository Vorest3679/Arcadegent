"""DTOs shared by the speech input endpoints."""

from __future__ import annotations

from pydantic import BaseModel


class SpeechConfigDto(BaseModel):
    """What the browser needs to decide whether to show the voice button."""

    enabled: bool
    max_duration_seconds: float
    max_audio_bytes: int


class SpeechTranscriptionDto(BaseModel):
    text: str
    duration_ms: int | None = None
