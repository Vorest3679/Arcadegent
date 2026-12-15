"""Regression tests for P0-2: minimal /health, restricted /internal/health, and MCP secret redaction."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.agent.tools.mcp.discovery import mask_url, public_url_origin, sanitize_mcp_error
from app.agent.tools.mcp.dispatcher import MCPDispatcher
from app.agent.tools.mcp.gateway import MCPToolGateway
from app.agent.tools.mcp.models import MCPServerConfig, MCPToolDescriptor
from backend.app.tests.integration.support._api_test_support import _build_client


def test_mask_url_and_public_origin_strip_secrets() -> None:
    raw = "https://user:pass123@mcp.amap.com/mcp/v2?key=SECRET_KEY&apiKey=SECRET_2&token=TOK&access_token=AT&secret=SEC&password=PWD&safe=ok#frag"
    masked = mask_url(raw)
    assert masked is not None
    for secret in ("user", "pass123", "SECRET_KEY", "SECRET_2", "TOK", "AT", "SEC", "PWD", "frag"):
        assert secret not in masked
    assert "safe=ok" in masked
    assert public_url_origin(raw) == "https://mcp.amap.com"


def test_mcp_gateway_and_dispatcher_redact_401_url_secrets() -> None:
    secret_url = "https://user:pw@mcp.amap.com/mcp?key=SECRET_AMAP_KEY_999&token=TOK_888"

    class FailingClientManager:
        async def list_tools(self, config):
            raise RuntimeError(f"Client error '401 Unauthorized' for url '{secret_url}'")

        async def call_tool(self, *, config, remote_name, arguments):
            raise RuntimeError(f"Client error '401 Unauthorized' for url '{secret_url}'")

    config = MCPServerConfig(name="amap", enabled=True, source={"url": secret_url}, url=secret_url)
    gateway = MCPToolGateway(servers=[config], client_manager=FailingClientManager())  # type: ignore[arg-type]
    asyncio.run(gateway.refresh())

    health = gateway.health()
    server_state = health["servers"]["amap"]
    assert server_state["url"] == "https://mcp.amap.com"
    assert server_state["last_error"] == "mcp_http_401"
    assert "SECRET_AMAP_KEY_999" not in str(health)
    assert "TOK_888" not in str(health)
    assert "pw" not in str(health)

    dispatcher = MCPDispatcher(client_manager=FailingClientManager())  # type: ignore[arg-type]
    descriptor = MCPToolDescriptor(
        server_name="amap",
        remote_name="route",
        local_name="mcp__amap__route",
        description="route",
        input_schema={"type": "object", "properties": {}},
    )
    result = asyncio.run(dispatcher.execute(config=config, descriptor=descriptor, raw_arguments={}))
    assert result.status == "failed"
    assert result.error_message == "mcp_http_401"
    assert "SECRET_AMAP_KEY_999" not in str(result.output)

    # Also test sanitize_mcp_error with response.status_code and timeout
    exc_with_resp = RuntimeError("sensitive https://example.com?api_key=XYZ")
    exc_with_resp.response = SimpleNamespace(status_code=403)  # type: ignore[attr-defined]
    assert sanitize_mcp_error(exc_with_resp) == "mcp_http_403"
    assert sanitize_mcp_error(TimeoutError("secret")) == "mcp_timeout"


def test_public_health_is_minimal_and_internal_health_is_restricted(
    tmp_path: Path, monkeypatch
) -> None:
    client = _build_client(tmp_path)
    pub = client.get("/health")
    assert pub.status_code == 200
    assert pub.json() == {"status": "ok"}

    # Direct loopback works when INTERNAL_HEALTH_TOKEN is unset.
    assert client.get("/internal/health").status_code == 200

    # Forwarded requests are rejected even if peer is loopback.
    assert client.get("/internal/health", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 404

    # Non-loopback peer is rejected.
    external = TestClient(client.app, client=("203.0.113.9", 54321))
    external.portal = client.portal
    assert external.get("/internal/health").status_code == 404
    assert external.get("/health").json() == {"status": "ok"}

    # When INTERNAL_HEALTH_TOKEN is configured, token is strictly required even from loopback.
    monkeypatch.setenv("INTERNAL_HEALTH_TOKEN", "ops-secret-token")
    token_client = _build_client(tmp_path)
    assert token_client.get("/internal/health").status_code == 404
    assert token_client.get("/internal/health", headers={"Authorization": "Bearer wrong"}).status_code == 404
    # Non-ASCII raw latin-1 Authorization bytes must return 404 rather than 500 TypeError.
    assert (
        token_client.get(
            "/internal/health",
            headers=[(b"authorization", b"Bearer \xe9-invalid")],
        ).status_code
        == 404
    )
    ok = token_client.get(
        "/internal/health",
        headers={"Authorization": "Bearer ops-secret-token"},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "ok"
