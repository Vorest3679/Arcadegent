"""Integration tests for public discovery endpoints: OpenAPI, llms.txt, agents.txt, robots.txt."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.api.http.public_discovery import PUBLIC_OPENAPI_ALLOWED_PATHS, PUBLIC_OPENAPI_PATH
from backend.app.tests.integration.support._api_test_support import _build_client

_REPO_ROOT = Path(__file__).resolve().parents[5]


def test_public_openapi_available_in_prod_while_internal_docs_remain_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
    monkeypatch.delenv("PUBLIC_SITE_URL", raising=False)
    monkeypatch.setenv("PUBLIC_API_ENABLED", "false")

    client = _build_client(tmp_path)
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404

    resp = client.get(PUBLIC_OPENAPI_PATH)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")
    assert resp.headers["cache-control"] == "public, max-age=300"

    schema = resp.json()
    paths = schema["paths"]
    assert set(paths.keys()) == PUBLIC_OPENAPI_ALLOWED_PATHS
    assert schema["info"]["x-public-chat-enabled"] is False
    assert "servers" not in schema

    # Private/browser-only/internal endpoints must never appear in the public schema.
    for excluded in (
        "/internal/health",
        "/internal/ready",
        "/api/chat",
        "/api/chat/sessions",
        "/api/chat/identity",
        "/api/stream/{session_id}",
        "/api/location/reverse-geocode",
        "/api/speech/transcriptions",
        "/api/capabilities",
        PUBLIC_OPENAPI_PATH,
    ):
        assert excluded not in paths

    # Bearer BYOK security scheme applies only to /api/v1/chat* operations.
    schemes = schema["components"]["securitySchemes"]
    assert schemes["DeepSeekBearerAuth"]["type"] == "http"
    assert schemes["DeepSeekBearerAuth"]["scheme"] == "bearer"
    for path, path_item in paths.items():
        for method, operation in path_item.items():
            if path == "/api/v1/chat" or path.startswith("/api/v1/chat/"):
                assert operation.get("security") == [{"DeepSeekBearerAuth": []}]
                param_names = [
                    p.get("name", "").lower()
                    for p in operation.get("parameters", [])
                    if isinstance(p, dict)
                ]
                assert "authorization" not in param_names
            else:
                assert "security" not in operation

    # Public Chat API v1 response schemas and error contract must be populated.
    schemas = schema["components"]["schemas"]
    for model_name in (
        "PublicChatRequest",
        "PublicChatResponse",
        "PublicSessionResponse",
        "PublicCancelResponse",
        "PublicErrorResponse",
    ):
        assert model_name in schemas

    post_chat_responses = paths["/api/v1/chat"]["post"]["responses"]
    assert "application/json" in post_chat_responses["200"]["content"]
    assert "text/event-stream" in post_chat_responses["200"]["content"]
    for code in ("202", "401", "404", "409", "413", "422", "429", "503"):
        assert code in post_chat_responses

    sse_events_200 = paths["/api/v1/chat/sessions/{session_id}/runs/{run_id}/events"]["get"][
        "responses"
    ]["200"]
    assert set(sse_events_200["content"].keys()) == {"text/event-stream"}


def test_full_dev_openapi_preserves_bearer_auth_and_sse_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)

    client = _build_client(tmp_path)
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    schema = resp.json()

    schemes = schema["components"]["securitySchemes"]
    assert schemes["DeepSeekBearerAuth"]["type"] == "http"
    assert schemes["DeepSeekBearerAuth"]["scheme"] == "bearer"

    paths = schema["paths"]
    for chat_path, method in (
        ("/api/v1/chat", "post"),
        ("/api/v1/chat/sessions/{session_id}", "get"),
        ("/api/v1/chat/sessions/{session_id}/runs/{run_id}/events", "get"),
        ("/api/v1/chat/sessions/{session_id}/runs/{run_id}/cancel", "post"),
    ):
        assert paths[chat_path][method].get("security") == [{"DeepSeekBearerAuth": []}]

    sse_events_200 = paths["/api/v1/chat/sessions/{session_id}/runs/{run_id}/events"]["get"][
        "responses"
    ]["200"]
    assert set(sse_events_200["content"].keys()) == {"text/event-stream"}


def test_public_discovery_reflects_public_api_enabled_and_canonical_site_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("PUBLIC_API_ENABLED", "true")
    monkeypatch.setenv("PUBLIC_API_PRINCIPAL_PEPPER", "test-pepper-value")
    monkeypatch.setenv("PUBLIC_SITE_URL", "https://arcade.example.com/")

    client = _build_client(tmp_path)
    spoofed_headers = {"Host": "evil.example.net"}

    openapi_resp = client.get(PUBLIC_OPENAPI_PATH, headers=spoofed_headers)
    assert openapi_resp.status_code == 200
    openapi_data = openapi_resp.json()
    assert openapi_data["servers"] == [{"url": "https://arcade.example.com"}]
    assert openapi_data["info"]["x-public-chat-enabled"] is True
    assert "evil.example.net" not in openapi_resp.text

    llms_resp = client.get("/llms.txt", headers=spoofed_headers)
    assert llms_resp.status_code == 200
    assert llms_resp.headers["content-type"].startswith("text/markdown")
    assert llms_resp.headers["cache-control"] == "public, max-age=300"
    assert "# Arcadegent" in llms_resp.text
    assert "https://arcade.example.com/api/v1/openapi.json" in llms_resp.text
    assert "https://arcade.example.com/agents.txt" in llms_resp.text
    assert "enabled on this deployment" in llms_resp.text
    assert "MPL-2.0" in llms_resp.text
    assert "evil.example.net" not in llms_resp.text

    agents_resp = client.get("/agents.txt", headers=spoofed_headers)
    assert agents_resp.status_code == 200
    assert agents_resp.headers["content-type"].startswith("text/plain")
    assert agents_resp.headers["cache-control"] == "public, max-age=300"
    assert "OpenAPI: https://arcade.example.com/api/v1/openapi.json" in agents_resp.text
    assert "LLMs: https://arcade.example.com/llms.txt" in agents_resp.text
    assert "Public-Chat-API: enabled" in agents_resp.text
    assert "Allow: /api/v1/chat" in agents_resp.text
    assert "Disallow: /api/chat" in agents_resp.text
    assert "evil.example.net" not in agents_resp.text


def test_llms_and_agents_reflect_disabled_public_chat_and_relative_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PUBLIC_API_ENABLED", "false")
    monkeypatch.delenv("PUBLIC_SITE_URL", raising=False)

    client = _build_client(tmp_path)

    llms_resp = client.get("/llms.txt")
    assert llms_resp.status_code == 200
    assert "(/api/v1/openapi.json)" in llms_resp.text
    assert "disabled on this deployment" in llms_resp.text

    agents_resp = client.get("/agents.txt")
    assert agents_resp.status_code == 200
    assert "OpenAPI: /api/v1/openapi.json" in agents_resp.text
    assert "Public-Chat-API: disabled" in agents_resp.text
    assert "Disallow: /api/v1/chat" in agents_resp.text
    assert "Allow: /api/arcades" in agents_resp.text
    assert "Allow: /api/v1/openapi.json" in agents_resp.text


def test_robots_txt_policy_and_static_file_parity(tmp_path: Path) -> None:
    client = _build_client(tmp_path)
    resp = client.get("/robots.txt")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    assert resp.headers["cache-control"] == "public, max-age=3600"

    static_robots = (_REPO_ROOT / "apps" / "web" / "public" / "robots.txt").read_text(
        encoding="utf-8"
    )
    assert resp.text == static_robots

    assert "Allow: /api/v1/openapi.json" in resp.text
    assert "Allow: /llms.txt" in resp.text
    assert "Allow: /agents.txt" in resp.text
    assert "Disallow: /internal/" in resp.text
    assert "Disallow: /chat" in resp.text
    assert "Disallow: /map-tiles/" in resp.text
    assert "Disallow: /api/" in resp.text
    for training_bot in ("GPTBot", "ClaudeBot", "CCBot", "Bytespider", "Google-Extended"):
        assert f"User-agent: {training_bot}" in resp.text
    assert "User-agent: OAI-SearchBot" not in resp.text
    assert "User-agent: PerplexityBot" not in resp.text


@pytest.mark.parametrize(
    "bad_url",
    [
        "arcade.example.com",
        "ftp://arcade.example.com",
        "https://user:pass@arcade.example.com",
        "https://arcade.example.com?x=1",
        "https://arcade.example.com#section",
        "https://arcade.example.com bad",
    ],
)
def test_invalid_public_site_url_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_url: str
) -> None:
    monkeypatch.setenv("PUBLIC_SITE_URL", bad_url)
    with pytest.raises(ValueError, match="invalid_public_site_url"):
        _build_client(tmp_path)
