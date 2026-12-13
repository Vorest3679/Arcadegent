"""Integration tests for the speech transcription HTTP API."""

from __future__ import annotations

from dataclasses import replace

import httpx
import pytest

from app.services.speech.asr_client import AsrConfig, DeepSeekAsrClient
from app.services.speech.rate_limit import SpeechRateLimiter
from app.tests.fixtures.audio_samples import make_mp4, make_wav, make_webm
from backend.app.tests.integration.support._api_test_support import _build_client


def _install_client(client, handler) -> None:
    client.app.state.container.speech_asr = DeepSeekAsrClient(
        AsrConfig(api_key="test-key", base_url="https://api.deepseek.com", timeout_seconds=5),
        transport=httpx.MockTransport(handler),
    )


def test_speech_config_reflects_provider_availability(tmp_path) -> None:
    client = _build_client(tmp_path)

    disabled = client.get("/api/speech/config")
    assert disabled.status_code == 200
    assert disabled.json() == {
        "enabled": False,
        "max_duration_seconds": 120.0,
        "max_audio_bytes": 8 * 1024 * 1024,
    }

    _install_client(client, lambda request: httpx.Response(200, json={"text": "hi"}))
    enabled = client.get("/api/speech/config")
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True


def _assert_wav_forwarded(request: httpx.Request) -> bytes:
    body = request.read()
    assert b'filename="speech.wav"' in body
    assert b"audio/wav" in body
    offset = body.index(b"RIFF")
    wav = body[offset:]
    assert wav[8:12] == b"WAVE"
    assert int.from_bytes(wav[22:24], "little") == 1  # mono
    assert int.from_bytes(wav[24:28], "little") == 16000
    assert int.from_bytes(wav[34:36], "little") == 16
    return wav


@pytest.mark.parametrize(
    ("filename", "payload_fn", "mime", "expected_text", "duration_ms"),
    [
        ("speech.wav", lambda: make_wav(seconds=1.5), "audio/wav", "上海有哪些机厅", 1500),
        ("speech.webm", lambda: make_webm(1.0), "audio/webm", "webm 语音", 1000),
        ("speech.mp4", lambda: make_mp4(1.0), "audio/mp4", "mp4 语音", 1000),
    ],
    ids=["wav", "webm-opus", "mp4-aac"],
)
def test_transcribes_and_transcodes_audio_before_forwarding(
    tmp_path, filename: str, payload_fn, mime: str, expected_text: str, duration_ms: int
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"request_id": "req_1", "text": expected_text, "duration_ms": duration_ms},
        )

    client = _build_client(tmp_path)
    _install_client(client, handler)

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": (filename, payload_fn(), mime)},
    )

    assert response.status_code == 200
    assert response.json() == {"text": expected_text, "duration_ms": duration_ms}
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == "Bearer test-key"
    assert str(requests[0].url) == "https://api.deepseek.com/v1/tools/asr"
    assert len(_assert_wav_forwarded(requests[0])) > 44


def test_unconfigured_provider_returns_503(tmp_path) -> None:
    client = _build_client(tmp_path)

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.wav", make_wav(), "audio/wav")},
    )

    assert response.status_code == 503
    assert "未配置" in response.json()["detail"]


def test_rejects_invalid_and_overlong_audio_before_calling_provider(tmp_path) -> None:
    def fail_if_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError("invalid or overlong audio must not reach the provider")

    client = _build_client(tmp_path)
    _install_client(client, fail_if_called)
    client.app.state.container.settings = replace(
        client.app.state.container.settings, asr_max_duration_seconds=1
    )

    cases = [
        ("speech.webm", make_webm(2.0), "audio/webm", "录音超过 1 秒"),
        ("speech.wav", make_wav(seconds=1.5), "audio/wav", "录音超过"),
        ("speech.webm", b"not-audio", "audio/webm", "音频格式不受支持"),
        ("speech.ogg", b"OggS" + b"\x00" * 128, "audio/ogg", "音频格式不受支持"),
    ]
    for filename, payload, mime, expected_detail in cases:
        response = client.post("/api/speech/transcriptions", files={"file": (filename, payload, mime)})
        assert response.status_code == 400
        assert expected_detail in response.json()["detail"]


def test_rejects_oversized_multipart_body_before_parsing(tmp_path) -> None:
    client = _build_client(tmp_path)
    _install_client(client, lambda request: httpx.Response(200, json={"text": "hi"}))
    client.app.state.container.settings = replace(
        client.app.state.container.settings, asr_max_audio_bytes=1000
    )

    # The file itself is small; the extra multipart field pushes the declared
    # body over the budget, so the speech route must reject before parsing.
    response = client.post(
        "/api/speech/transcriptions",
        headers={"Origin": "http://localhost:5173"},
        files={
            "file": ("speech.wav", make_wav(seconds=0.01), "audio/wav"),
            "padding": ("pad.bin", b"x" * 20_000, "application/octet-stream"),
        },
    )

    assert response.status_code == 413
    assert "录音文件过大" in response.json()["detail"]
    # The route guard runs inside CORS so the browser can read the error body.
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_rejects_oversized_upload_before_calling_provider(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("oversized audio must not reach the provider")

    client = _build_client(tmp_path)
    _install_client(client, handler)
    client.app.state.container.settings = replace(
        client.app.state.container.settings, asr_max_audio_bytes=100
    )

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.wav", b"x" * 101, "audio/wav")},
    )

    assert response.status_code == 413
    assert "录音文件过大" in response.json()["detail"]


def test_rate_limit_returns_retry_after(tmp_path, chat_clock) -> None:
    client = _build_client(tmp_path)
    _install_client(client, lambda request: httpx.Response(200, json={"text": "hi"}))
    client.app.state.container.speech_rate_limiter = SpeechRateLimiter(
        limit=1, window_seconds=60, clock=chat_clock
    )
    audio = make_wav()

    first = client.post("/api/speech/transcriptions", files={"file": ("speech.wav", audio, "audio/wav")})
    second = client.post("/api/speech/transcriptions", files={"file": ("speech.wav", audio, "audio/wav")})

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.headers["Retry-After"] == "60"
    assert "过于频繁" in second.json()["detail"]


def test_provider_failure_is_translated(tmp_path) -> None:
    client = _build_client(tmp_path)
    _install_client(client, lambda request: httpx.Response(503, text="busy"))

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.wav", make_wav(), "audio/wav")},
    )

    assert response.status_code == 503
    assert "繁忙" in response.json()["detail"]
