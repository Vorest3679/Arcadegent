"""Integration tests for the speech transcription HTTP API."""

from __future__ import annotations

import struct
from dataclasses import replace

import httpx

from app.services.speech.asr_client import AsrConfig, DeepSeekAsrClient
from app.services.speech.rate_limit import SpeechRateLimiter
from app.tests.fixtures.audio_samples import make_mp4, make_webm
from backend.app.tests.integration.support._api_test_support import _build_client


def make_wav(*, seconds: float = 1.0, sample_rate: int = 16000) -> bytes:
    channels = 1
    bits_per_sample = 16
    block_align = channels * bits_per_sample // 8
    byte_rate = sample_rate * block_align
    data_size = int(seconds * sample_rate) * block_align
    fmt_chunk = struct.pack(
        "<HHIIHH", 1, channels, sample_rate, byte_rate, block_align, bits_per_sample
    )
    body = (
        b"fmt "
        + struct.pack("<I", len(fmt_chunk))
        + fmt_chunk
        + b"data"
        + struct.pack("<I", data_size)
        + b"\x00" * data_size
    )
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body


def _install_client(client, handler) -> None:
    client.app.state.container.speech_asr = DeepSeekAsrClient(
        AsrConfig(api_key="test-key", base_url="https://api.deepseek.com", timeout_seconds=5),
        transport=httpx.MockTransport(handler),
    )


def test_speech_config_is_disabled_without_api_key(tmp_path) -> None:
    client = _build_client(tmp_path)

    response = client.get("/api/speech/config")

    assert response.status_code == 200
    assert response.json() == {
        "enabled": False,
        "max_duration_seconds": 120.0,
        "max_audio_bytes": 8 * 1024 * 1024,
    }


def test_speech_config_reports_enabled_after_provider_injection(tmp_path) -> None:
    client = _build_client(tmp_path)
    _install_client(client, lambda request: httpx.Response(200, json={"text": "hi"}))

    response = client.get("/api/speech/config")

    assert response.status_code == 200
    assert response.json()["enabled"] is True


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


def test_transcribes_wav_and_returns_text(tmp_path) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"request_id": "req_1", "text": "上海有哪些机厅", "duration_ms": 1500},
        )

    client = _build_client(tmp_path)
    _install_client(client, handler)

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.wav", make_wav(seconds=1.5), "audio/wav")},
    )

    assert response.status_code == 200
    assert response.json() == {"text": "上海有哪些机厅", "duration_ms": 1500}
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == "Bearer test-key"
    assert str(requests[0].url) == "https://api.deepseek.com/v1/tools/asr"
    assert len(_assert_wav_forwarded(requests[0])) > 44


def test_transcodes_webm_before_forwarding(tmp_path) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"text": "webm 语音", "duration_ms": 1000})

    client = _build_client(tmp_path)
    _install_client(client, handler)

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.webm", make_webm(1.0), "audio/webm")},
    )

    assert response.status_code == 200
    assert response.json()["text"] == "webm 语音"
    assert len(_assert_wav_forwarded(requests[0])) > 44


def test_transcodes_safari_mp4_before_forwarding(tmp_path) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"text": "mp4 语音", "duration_ms": 1000})

    client = _build_client(tmp_path)
    _install_client(client, handler)

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.mp4", make_mp4(1.0), "audio/mp4")},
    )

    assert response.status_code == 200
    assert response.json()["text"] == "mp4 语音"
    assert len(_assert_wav_forwarded(requests[0])) > 44


def test_rejects_overlong_webm_recording(tmp_path) -> None:
    client = _build_client(tmp_path)
    _install_client(client, lambda request: httpx.Response(200, json={"text": "hi"}))
    client.app.state.container.settings = replace(
        client.app.state.container.settings, asr_max_duration_seconds=1
    )

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.webm", make_webm(2.0), "audio/webm")},
    )

    assert response.status_code == 400
    assert "录音超过 1 秒" in response.json()["detail"]


def test_unconfigured_provider_returns_503(tmp_path) -> None:
    client = _build_client(tmp_path)

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.wav", make_wav(), "audio/wav")},
    )

    assert response.status_code == 503
    assert "未配置" in response.json()["detail"]


def test_rejects_unsupported_audio_container(tmp_path) -> None:
    client = _build_client(tmp_path)
    _install_client(client, lambda request: httpx.Response(200, json={"text": "hi"}))

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.webm", b"not-audio", "audio/webm")},
    )

    assert response.status_code == 400
    assert "音频格式不受支持" in response.json()["detail"]


def test_rejects_corrupt_ogg_container(tmp_path) -> None:
    client = _build_client(tmp_path)
    _install_client(client, lambda request: httpx.Response(200, json={"text": "hi"}))

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.ogg", b"OggS" + b"\x00" * 128, "audio/ogg")},
    )

    assert response.status_code == 400
    assert "音频格式不受支持" in response.json()["detail"]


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


def test_rejects_audio_longer_than_configured_limit(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("overlong audio must not reach the provider")

    client = _build_client(tmp_path)
    _install_client(client, handler)
    client.app.state.container.settings = replace(
        client.app.state.container.settings, asr_max_duration_seconds=0.5
    )

    response = client.post(
        "/api/speech/transcriptions",
        files={"file": ("speech.wav", make_wav(seconds=1), "audio/wav")},
    )

    assert response.status_code == 400
    assert "录音超过" in response.json()["detail"]


def test_rate_limit_returns_retry_after(tmp_path) -> None:
    class Clock:
        now = 0.0

        def __call__(self) -> float:
            return self.now

    clock = Clock()
    client = _build_client(tmp_path)
    _install_client(client, lambda request: httpx.Response(200, json={"text": "hi"}))
    client.app.state.container.speech_rate_limiter = SpeechRateLimiter(
        limit=1, window_seconds=60, clock=clock
    )
    audio = make_wav()

    first = client.post(
        "/api/speech/transcriptions", files={"file": ("speech.wav", audio, "audio/wav")}
    )
    second = client.post(
        "/api/speech/transcriptions", files={"file": ("speech.wav", audio, "audio/wav")}
    )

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
