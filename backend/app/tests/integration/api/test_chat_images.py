from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent.context.assembler import ContextAssembler
from app.agent.llm.llm_config import LLMConfig
from app.agent.llm.provider_adapter import (
    ERROR_IMAGE_INVALID,
    ERROR_IMAGE_NOT_SUPPORTED,
    ModelResponse,
    ProviderAdapter,
    _classify_http_error,
)
from app.agent.runtime.session_state import AgentSessionState, AgentTurn
from app.agent.subagents.roster import AgentDefinition
from app.protocol.image_validation import (
    ImageValidationError,
    validate_image_limits,
    validate_image_source,
)
from app.protocol.messages import ChatImageInput, ChatRequest
from app.protocol.public_api import PublicChatRequest
from app.services.chat.chat_session_summary import build_preview, build_title
from backend.app.tests.integration.support._api_test_support import (
    InMemorySessionStateRepository,
    _authenticate_client,
    _build_client,
)

# Real decodable 1x1 raster payloads for each supported format.
_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)
_JPEG_BYTES = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////"
    "////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAA"
    "AAAAAAAAAAAAAP/aAAgBAQABPxA="
)
_GIF_BYTES = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01"
    b"\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)
_WEBP_BYTES = base64.b64decode("UklGRh4AAABXRUJQVlA4TBEAAAAvAAAAAAfQ//73v/+BiOh/AAA=")


def _data_url(mime: str, payload: bytes) -> str:
    return f"data:{mime};base64,{base64.b64encode(payload).decode('ascii')}"


PNG_DATA_URL = _data_url("image/png", _PNG_BYTES)
JPEG_DATA_URL = _data_url("image/jpeg", _JPEG_BYTES)
GIF_DATA_URL = _data_url("image/gif", _GIF_BYTES)
WEBP_DATA_URL = _data_url("image/webp", _WEBP_BYTES)


@pytest.mark.parametrize(
    ("mime", "payload"),
    [
        ("image/png", _PNG_BYTES),
        ("image/jpeg", _JPEG_BYTES),
        ("image/gif", _GIF_BYTES),
        ("image/webp", _WEBP_BYTES),
    ],
)
def test_validate_base64_image_accepts_supported_raster_formats(mime: str, payload: bytes) -> None:
    normalized = validate_image_source(_data_url(mime, payload))
    assert normalized.is_base64 is True
    assert normalized.mime_type == mime
    assert normalized.size_bytes == len(payload)
    assert normalized.width == 1
    assert normalized.height == 1
    assert normalized.url.startswith(f"data:{mime};base64,")


def test_validate_image_rejects_svg_spoofed_magic_and_corrupted_payloads() -> None:
    svg_url = _data_url("image/svg+xml", b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    with pytest.raises(ImageValidationError) as exc_svg:
        validate_image_source(svg_url)
    assert exc_svg.value.code == "unsupported_image_type"

    spoofed = _data_url("image/png", _JPEG_BYTES)
    with pytest.raises(ImageValidationError) as exc_spoof:
        validate_image_source(spoofed)
    assert exc_spoof.value.code == "image_mime_mismatch"

    with pytest.raises(ImageValidationError) as exc_b64:
        validate_image_source("data:image/png;base64,not-valid-base64!!!")
    assert exc_b64.value.code == "invalid_image_base64"

    # Truncated / header-only payloads must be rejected by real image decoding.
    for mime, truncated in (
        ("image/png", b"\x89PNG\r\n\x1a\n"),
        ("image/jpeg", b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"),
        ("image/gif", b"GIF89a\x00\x00"),
        ("image/webp", b"RIFF\x18\x00\x00\x00WEBPVP8L\x0c\x00\x00\x00"),
    ):
        with pytest.raises(ImageValidationError) as exc_corrupt:
            validate_image_source(_data_url(mime, truncated))
        assert exc_corrupt.value.code == "corrupted_image"


def test_chat_image_input_overwrites_spoofed_dimensions_with_decoded_size() -> None:
    image = ChatImageInput(url=PNG_DATA_URL, width=9999, height=8888, name="shot.png")
    assert image.width == 1
    assert image.height == 1


def test_oversized_resolution_static_image_is_downscaled_to_1080p_webp() -> None:
    import io
    import av

    def _encode_png(width: int, height: int) -> str:
        buf = io.BytesIO()
        with av.open(buf, mode="w", format="image2pipe") as container:
            stream = container.add_stream("png", rate=1)
            stream.width = width
            stream.height = height
            stream.pix_fmt = "rgb24"
            frame = av.VideoFrame(width, height, "rgb24")
            for pkt in stream.encode(frame):
                container.mux(pkt)
            for pkt in stream.encode(None):
                container.mux(pkt)
        return _data_url("image/png", buf.getvalue())

    # 1920x1080 (standard 1080p) stays intact without unnecessary downscaling.
    exact_1080p = ChatImageInput(url=_encode_png(1920, 1080), mime_type="image/png", name="hd.png")
    assert exact_1080p.mime_type == "image/png"
    assert exact_1080p.width == 1920
    assert exact_1080p.height == 1080

    # 2560x1440 (1440p) proportionally scales down to 1920x1080 WebP.
    large = ChatImageInput(url=_encode_png(2560, 1440), mime_type="image/png", name="qhd.png")
    assert large.mime_type == "image/webp"
    assert large.url.startswith("data:image/webp;base64,")
    assert large.width == 1920
    assert large.height == 1080
    assert large.size_bytes is not None and large.size_bytes > 0


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://example.com/a.png",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://user:pass@example.com/a.png",
        "https://localhost/a.png",
        "https://sub.localhost/a.png",
        "https://127.0.0.1/a.png",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.5/a.png",
        "https://192.168.1.2/a.png",
        "https://[::1]/a.png",
        "https://[::ffff:127.0.0.1]/a.png",
        "https://intranet/a.png",
        "https://example.com/" + "a" * 2048,
    ],
)
def test_validate_https_image_url_blocks_unsafe_targets(bad_url: str) -> None:
    with pytest.raises(ImageValidationError):
        validate_image_source(bad_url)


def test_validate_https_image_url_accepts_public_https() -> None:
    normalized = validate_image_source("https://cdn.example.com/arcade/photo.png?w=800")
    assert normalized.is_base64 is False
    assert normalized.url == "https://cdn.example.com/arcade/photo.png?w=800"
    assert normalized.size_bytes is None


def test_chat_request_allows_image_only_and_rejects_empty_turn() -> None:
    image_only = ChatRequest(images=[ChatImageInput(url=PNG_DATA_URL, name="dir/shot.png")])
    assert image_only.message == ""
    assert len(image_only.images) == 1
    assert image_only.images[0].name == "dir shot.png"

    public_image_only = PublicChatRequest(images=[ChatImageInput(url=PNG_DATA_URL)])
    assert public_image_only.message == ""
    assert len(public_image_only.images) == 1

    with pytest.raises(ValueError):
        ChatRequest(message="   ")
    with pytest.raises(ValueError):
        PublicChatRequest(message="")


def test_validate_image_limits_enforces_count_and_byte_budgets() -> None:
    item = ChatImageInput(url=PNG_DATA_URL)
    with pytest.raises(ImageValidationError) as exc_count:
        validate_image_limits([item, item], max_count=1, max_bytes=1024, max_total_bytes=4096)
    assert exc_count.value.status_code == 422

    with pytest.raises(ImageValidationError) as exc_single:
        validate_image_limits([item], max_count=4, max_bytes=10, max_total_bytes=4096)
    assert exc_single.value.status_code == 413

    with pytest.raises(ImageValidationError) as exc_total:
        validate_image_limits([item, item], max_count=4, max_bytes=len(_PNG_BYTES), max_total_bytes=len(_PNG_BYTES))
    assert exc_total.value.status_code == 413


class _StubPromptLoader:
    def base_prompt(self) -> str:
        return "base"

    def agent_prompt(self, subagent: AgentDefinition) -> str:
        return f"agent:{subagent.name}"


def test_context_assembler_and_provider_adapter_build_multimodal_payloads() -> None:
    assembler = ContextAssembler(prompt_loader=_StubPromptLoader())
    subagent = AgentDefinition(name="main_agent", role="entry", prompt="main", allowed_tools=())
    state = AgentSessionState(
        session_id="s_mm",
        turns=[
            AgentTurn(
                role="user",
                content="这是哪台机台？",
                payload={
                    "images": [{"url": PNG_DATA_URL, "mime_type": "image/png"}],
                    "context_updates": ['runtime_state.city has updated: "南京"'],
                },
            ),
            AgentTurn(role="assistant", content="这是舞萌 DX。"),
            AgentTurn(
                role="user",
                content="",
                payload={"images": [{"url": "https://cdn.example.com/cab.jpg"}]},
            ),
        ],
    )
    built = assembler.build(session_state=state, request=None, subagent=subagent)
    assert built.messages[0]["role"] == "user"
    assert built.messages[0]["content"] == [
        {"type": "text", "text": '[context_updates]\nruntime_state.city has updated: "南京"\n\n这是哪台机台？'},
        {"type": "image_url", "image_url": {"url": PNG_DATA_URL}},
    ]
    assert built.messages[2]["content"] == [
        {"type": "image_url", "image_url": {"url": "https://cdn.example.com/cab.jpg"}},
    ]

    chat_adapter = ProviderAdapter(
        LLMConfig(
            api_key="test-key",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            timeout_seconds=10.0,
            temperature=0.2,
            max_tokens=1024,
            api_mode="chat_completions",
        )
    )
    _, chat_payload = chat_adapter._build_chat_request(
        instructions="sys",
        messages=built.messages,
        tools=[],
        tool_choice="none",
    )
    assert chat_payload["messages"][1]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": PNG_DATA_URL},
    }

    responses_adapter = ProviderAdapter(
        LLMConfig(
            api_key="test-key",
            base_url="https://api.openai.com/v1",
            model="gpt-4.1",
            timeout_seconds=10.0,
            temperature=0.2,
            max_tokens=1024,
            api_mode="responses",
        )
    )
    _, responses_payload = responses_adapter._build_responses_request(
        instructions="sys",
        messages=built.messages,
        tools=[],
        tool_choice="none",
    )
    assert responses_payload["input"][0]["content"] == [
        {"type": "input_text", "text": '[context_updates]\nruntime_state.city has updated: "南京"\n\n这是哪台机台？'},
        {"type": "input_image", "image_url": PNG_DATA_URL},
    ]
    assert responses_payload["input"][2]["content"] == [
        {"type": "input_image", "image_url": "https://cdn.example.com/cab.jpg"},
    ]


def test_http_error_classifier_distinguishes_download_failure_capability_and_generic() -> None:
    download_err = _classify_http_error(
        status_code=400,
        body_text="Invalid image_url: image download timed out",
        has_images=True,
    )
    assert download_err["type"] == ERROR_IMAGE_INVALID

    unsupported_err = _classify_http_error(
        status_code=400,
        body_text="unknown variant `image_url`, expected `text`",
        has_images=True,
    )
    assert unsupported_err["type"] == ERROR_IMAGE_NOT_SUPPORTED

    generic_err = _classify_http_error(
        status_code=400,
        body_text="Invalid parameter: temperature must be between 0 and 2",
        has_images=True,
    )
    assert generic_err["type"] == "http_error"
    assert generic_err["message"] == "http_error status=400"


@pytest.mark.anyio
async def test_provider_adapter_classifies_non_vision_400_without_leaking_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = ProviderAdapter(
        LLMConfig(
            api_key="test-key",
            base_url="https://api.deepseek.com",
            model="deepseek-text-only",
            timeout_seconds=10.0,
            temperature=0.2,
            max_tokens=1024,
            api_mode="chat_completions",
        )
    )

    class _FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> "_FakeAsyncClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def post(self, url: str, **kwargs: Any) -> httpx.Response:
            request = httpx.Request("POST", url)
            return httpx.Response(
                400,
                request=request,
                json={"error": {"message": "unknown variant `image_url`, expected `text` SECRET_INTERNAL"}},
            )

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)
    response = await adapter.complete(
        instructions="sys",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "看看图"},
                    {"type": "image_url", "image_url": {"url": PNG_DATA_URL}},
                ],
            }
        ],
        tools=[],
    )
    assert response.error is not None
    assert response.error["type"] == ERROR_IMAGE_NOT_SUPPORTED
    assert "SECRET_INTERNAL" not in response.error["message"]


def test_non_vision_rejection_allows_followup_text_turn_in_same_session(
    tmp_path: Path,
    chat_clock,
) -> None:
    store = InMemorySessionStateRepository()
    client = _build_client(tmp_path, session_store=store, chat_clock=chat_clock)
    _authenticate_client(client, "non-vision-owner")

    seen_calls: list[list[dict[str, Any]]] = []

    async def text_only_provider(**kwargs: Any) -> ModelResponse:
        messages = kwargs["messages"]
        seen_calls.append(messages)
        has_image = any(
            isinstance(msg.get("content"), list)
            and any(part.get("type") == "image_url" for part in msg["content"])
            for msg in messages
        )
        if has_image:
            return ModelResponse(
                status="failed",
                error={
                    "type": ERROR_IMAGE_NOT_SUPPORTED,
                    "status_code": 400,
                    "message": "当前配置的模型不支持图片输入，请切换至支持视觉理解的模型后重试。",
                },
            )
        return ModelResponse(text="文字续聊已恢复正常。", status="completed")

    provider = client.app.state.container.react_runtime._provider_adapter
    provider._config = provider._config.__class__(**{**provider._config.__dict__, "api_key": "k"})
    provider.complete = text_only_provider  # type: ignore[method-assign]

    # Turn 1: image is rejected by text-only model.
    first = client.post("/api/chat", json={"message": "", "images": [{"url": PNG_DATA_URL, "name": "cab.png"}]})
    assert first.status_code == 200
    assert "不支持图片输入" in first.json()["reply"]
    session_id = first.json()["session_id"]

    # Turn 2: plain text in the SAME session must NOT replay the rejected image.
    chat_clock.advance()
    second = client.post("/api/chat", json={"session_id": session_id, "message": "改用文字问一下附近机厅"})
    assert second.status_code == 200
    assert second.json()["reply"] == "文字续聊已恢复正常。"
    assert not any(
        isinstance(msg.get("content"), list)
        for msg in seen_calls[1]
    )

    # UI history detail still keeps the original uploaded image for display.
    detail = client.get(f"/api/chat/sessions/{session_id}").json()
    assert detail["status"] == "completed"
    assert len(detail["turns"][0]["images"]) == 1


def test_chat_images_persist_replay_in_followup_and_keep_working_memory_clean(
    tmp_path: Path,
    chat_clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = InMemorySessionStateRepository()
    client = _build_client(tmp_path, session_store=store, chat_clock=chat_clock)
    _authenticate_client(client, "img-owner")

    seen_messages: list[list[dict[str, Any]]] = []

    async def fake_complete(**kwargs: Any) -> ModelResponse:
        seen_messages.append(kwargs["messages"])
        return ModelResponse(text="图里是一台音游机台。", status="completed")

    provider = client.app.state.container.react_runtime._provider_adapter
    provider._config = provider._config.__class__(**{**provider._config.__dict__, "api_key": "k"})
    provider.complete = fake_complete  # type: ignore[method-assign]

    caplog.set_level("INFO")
    first = client.post(
        "/api/chat",
        json={
            "message": "",
            "images": [{"url": PNG_DATA_URL, "name": "cab.png", "width": 1, "height": 1}],
        },
    )
    assert first.status_code == 200
    session_id = first.json()["session_id"]
    first_content = seen_messages[0][-1]["content"]
    assert isinstance(first_content, list)
    assert {"type": "image_url", "image_url": {"url": PNG_DATA_URL}} in first_content

    # Logs must never leak the raw base64 payload.
    assert _PNG_BYTES[:8].hex() not in caplog.text
    assert PNG_DATA_URL not in caplog.text

    # Stored working_memory must not duplicate base64 blobs under last_request.
    saved = store.get_session_unscoped(session_id)
    assert saved is not None
    assert "images" not in (saved.working_memory.get("last_request") or {})
    assert build_title(saved.turns) == "[图片]"
    assert build_preview(saved.turns) == "图里是一台音游机台。"

    # Session detail projects compact replay references (no raw base64 bloat in detail JSON).
    detail = client.get(f"/api/chat/sessions/{session_id}").json()
    assert detail["turns"][0]["content"] == ""
    assert len(detail["turns"][0]["images"]) == 1
    projected_img = detail["turns"][0]["images"][0]
    image_id = projected_img["id"]
    assert image_id and image_id.startswith("img_")
    expected_replay_url = f"/api/chat/sessions/{session_id}/images/{image_id}"
    assert projected_img == {
        "id": image_id,
        "url": expected_replay_url,
        "replay_url": expected_replay_url,
        "name": "cab.png",
        "mime_type": "image/png",
        "size_bytes": len(_PNG_BYTES),
        "width": 1,
        "height": 1,
    }
    assert "data:image/png;base64," not in str(detail)

    # Authenticated owner can fetch binary bytes via the replay endpoint.
    replay_resp = client.get(expected_replay_url)
    assert replay_resp.status_code == 200
    assert replay_resp.content == _PNG_BYTES
    assert replay_resp.headers["content-type"] == "image/png"
    assert replay_resp.headers["x-content-type-options"] == "nosniff"

    # A different client cannot access another user's replay image.
    other_client = _build_client(tmp_path, session_store=store, chat_clock=chat_clock)
    _authenticate_client(other_client, "stranger")
    assert other_client.get(expected_replay_url).status_code == 404

    # Even if an unmigrated Supabase view strips turn.payload["images"] on display reads,
    # working_memory["image_replay"] still projects the replay reference without losing images.
    original_display = store.get_session_for_display

    def legacy_slim_display(sid: str, *, client_id: str):
        slim = original_display(sid, client_id=client_id)
        if slim is not None:
            for turn in slim.turns:
                if isinstance(turn.payload, dict):
                    turn.payload.pop("images", None)
        return slim

    store.get_session_for_display = legacy_slim_display  # type: ignore[method-assign]
    slim_detail = client.get(f"/api/chat/sessions/{session_id}").json()
    assert slim_detail["turns"][0]["images"] == [projected_img]
    assert client.get(expected_replay_url).status_code == 200
    store.get_session_for_display = original_display  # type: ignore[method-assign]

    # Markdown export keeps a clean placeholder instead of dumping base64.
    md_resp = client.get(f"/api/chat/sessions/{session_id}/export?format=markdown")
    assert md_resp.status_code == 200
    assert "cab.png" in md_resp.text
    assert "data:image/png;base64," not in md_resp.text

    # Follow-up turn still sends the earlier turn's image to the model.
    chat_clock.advance()
    second = client.post(
        "/api/chat",
        json={"session_id": session_id, "message": "它在哪个城市常见？"},
    )
    assert second.status_code == 200
    assert any(
        isinstance(msg.get("content"), list)
        and any(part.get("type") == "image_url" for part in msg["content"])
        for msg in seen_messages[1]
    )


def test_body_size_guard_allows_chat_images_while_protecting_other_routes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "2048")
    monkeypatch.setenv("IMAGE_MAX_COUNT", "2")
    monkeypatch.setenv("IMAGE_MAX_BYTES", "2048")
    monkeypatch.setenv("IMAGE_MAX_TOTAL_BYTES", "4096")
    client = _build_client(tmp_path)
    _authenticate_client(client, "limit-owner")

    # Non-chat route stays strictly bounded by MAX_REQUEST_BODY_BYTES.
    other = client.post(
        "/api/location/reverse-geocode",
        content=(" " * 3000).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert other.status_code == 413

    # Chat route accepts > 2048 bytes (up to chat body limit) but enforces IMAGE_MAX_COUNT=2.
    too_many = client.post(
        "/api/chat",
        json={
            "message": "看这三张",
            "images": [
                {"url": PNG_DATA_URL},
                {"url": JPEG_DATA_URL},
                {"url": WEBP_DATA_URL},
            ],
        },
    )
    assert too_many.status_code == 422

    # Oversized single decodable PNG (> IMAGE_MAX_BYTES=2048) returns 413.
    # Append a valid PNG tEXt chunk before IEND so the PNG stays fully decodable.
    big_png = _PNG_BYTES[:-12] + b"\x00\x00\x08\x00tEXt" + b"a" * 2048 + b"\x00\x00\x00\x00" + _PNG_BYTES[-12:]
    too_big = client.post(
        "/api/chat",
        json={"message": "大图", "images": [{"url": _data_url("image/png", big_png)}]},
    )
    assert too_big.status_code == 413


def test_public_chat_api_supports_images_and_chunked_413_error_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PUBLIC_API_ENABLED", "true")
    monkeypatch.setenv("IMAGE_MAX_COUNT", "1")
    monkeypatch.setenv("IMAGE_MAX_BYTES", "2048")
    monkeypatch.setenv("IMAGE_MAX_TOTAL_BYTES", "2048")
    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "2048")
    monkeypatch.setenv("CHAT_MAX_REQUEST_BODY_BYTES", "4096")

    captured: list[list[dict[str, Any]]] = []

    class _StubAdapter(ProviderAdapter):
        async def complete(self, **kwargs: Any) -> ModelResponse:
            captured.append(kwargs["messages"])
            return ModelResponse(text="已识别图片。", status="completed")

    def provider_factory(lease, stream, on_response):
        return _StubAdapter(
            LLMConfig(
                api_key="ephemeral",
                base_url="https://api.deepseek.com",
                model="deepseek-flash",
                timeout_seconds=10.0,
                temperature=0.2,
                max_tokens=1024,
            ),
            on_response=on_response,
        )

    async def preflight_ok(api_key: str, timeout: float) -> int:
        _ = (api_key, timeout)
        return 131072

    from app.core.config import Settings
    from app.core.container import build_container
    from app.main import create_app

    data_path = tmp_path / "arcades.jsonl"
    data_path.write_text('{"source":"fixture","id":1,"name":"Alpha"}\n', encoding="utf-8")
    monkeypatch.setenv("ARCADE_DATA_SOURCE", "jsonl")
    monkeypatch.setenv("ARCADE_DATA_JSONL", str(data_path))
    monkeypatch.setenv("ARCADE_GEO_CACHE_PATH", str(tmp_path / "geo.json"))
    monkeypatch.setenv("SESSION_STORAGE", "memory")
    monkeypatch.setenv("SUPABASE_URL", "")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "")

    app = create_app()
    settings = Settings.from_env()
    app.state.settings = settings
    app.state.container = build_container(
        settings,
        session_store=InMemorySessionStateRepository(),
        public_api_preflight_fn=preflight_ok,
        public_api_provider_factory=provider_factory,
    )

    with TestClient(app) as client:
        ok_resp = client.post(
            "/api/v1/chat",
            headers={"Authorization": "Bearer sk-test-public-image"},
            json={
                "message": "识别一下",
                "images": [{"url": "https://cdn.example.com/public.png", "name": "public.png"}],
            },
        )
        assert ok_resp.status_code == 200
        body = ok_resp.json()
        assert body["status"] == "completed"
        assert body["result"]["reply"] == "已识别图片。"
        public_content = captured[0][-1]["content"]
        assert isinstance(public_content, list)
        assert any(
            part.get("type") == "text" and "识别一下" in str(part.get("text") or "")
            for part in public_content
        )
        assert {"type": "image_url", "image_url": {"url": "https://cdn.example.com/public.png"}} in public_content

        # Enforce IMAGE_MAX_COUNT=1 on public API.
        too_many = client.post(
            "/api/v1/chat",
            headers={"Authorization": "Bearer sk-test-public-image"},
            json={
                "message": "",
                "images": [{"url": PNG_DATA_URL}, {"url": JPEG_DATA_URL}],
            },
        )
        assert too_many.status_code == 422
        assert too_many.json()["error"]["code"] == "invalid_request"

        # Enforce IMAGE_MAX_BYTES=2048 on public API -> 413 payload_too_large.
        big_png = _PNG_BYTES[:-12] + b"\x00\x00\x08\x00tEXt" + b"a" * 2048 + b"\x00\x00\x00\x00" + _PNG_BYTES[-12:]
        too_big = client.post(
            "/api/v1/chat",
            headers={"Authorization": "Bearer sk-test-public-image"},
            json={"images": [{"url": _data_url("image/png", big_png)}]},
        )
        assert too_big.status_code == 413
        assert too_big.json()["error"]["code"] == "payload_too_large"

        # Chunked transfer (no Content-Length) exceeding CHAT_MAX_REQUEST_BODY_BYTES
        # must preserve the exact PublicErrorResponse envelope.
        def chunked_body():
            for _ in range(6):
                yield b" " * 1024

        chunked = client.post(
            "/api/v1/chat",
            headers={
                "Authorization": "Bearer sk-test-public-image",
                "Content-Type": "application/json",
            },
            content=chunked_body(),
        )
        assert chunked.status_code == 413
        assert chunked.headers.get("cache-control") == "no-store"
        chunked_json = chunked.json()
        assert chunked_json["protocol_version"] == 1
        assert chunked_json["error"]["code"] == "payload_too_large"


def test_nginx_configs_allow_chat_image_body_limits_while_keeping_generic_api_tight() -> None:
    repo_root = Path(__file__).resolve().parents[5]
    for rel_path in ("apps/web/nginx.conf", "deploy/nginx/arcadegent.conf.example"):
        text = (repo_root / rel_path).read_text(encoding="utf-8")
        assert "location = /api/chat {" in text
        assert "location = /api/chat/sessions {" in text
        assert "location = /api/v1/chat {" in text
        assert "client_max_body_size 17m;" in text
        assert "location /api/ {" in text
        assert "client_max_body_size 512k;" in text
