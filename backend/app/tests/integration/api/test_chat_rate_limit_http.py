"""HTTP identity validation and cooldown contracts shared by chat entrypoints."""

import pytest
from fastapi.testclient import TestClient

from app.api.client_identity import CLIENT_COOKIE_NAME
from backend.app.tests.integration.support._api_test_support import (
    _authenticate_client,
    _build_client,
    _stub_provider_adapter,
)


@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/sessions"])
@pytest.mark.parametrize(
    "cookie_value",
    [None, "", "unsigned-value", "c_test.invalid-signature", "bad/id.sig"],
    ids=["missing", "empty", "unsigned", "tampered", "invalid-chars"],
)
def test_chat_requires_valid_client_cookie(tmp_path, path, cookie_value) -> None:
    client = _build_client(tmp_path, authenticate_as=None)
    if cookie_value is not None:
        client.cookies.set(CLIENT_COOKIE_NAME, cookie_value)
    response = client.post(path, json={"client_id": "forged-client", "message": "hello"})
    assert response.status_code == 401
    assert client.app.state.container.session_store.list_session_summaries(client_id="forged-client") == []


@pytest.mark.parametrize("first_path,second_path", [
    ("/api/chat", "/api/chat/sessions"),
    ("/api/chat/sessions", "/api/chat"),
])
@pytest.mark.parametrize("same_identity", ["client", "ip"])
def test_chat_entrypoints_share_cooldown(tmp_path, chat_clock, first_path, second_path, same_identity) -> None:
    client = _build_client(tmp_path, chat_clock=chat_clock)
    _stub_provider_adapter(client)
    first_peer = TestClient(client.app, client=("203.0.113.1", 50000))
    # Keep background dispatches on the already-started app's event loop.
    first_peer.portal = client.portal
    _authenticate_client(first_peer, "client-a")
    first = first_peer.post(first_path, json={"message": "hello"})
    assert first.status_code == (200 if first_path == "/api/chat" else 202)

    # Keep just one identity: either a new IP with the same client, or vice versa.
    peer_ip = "203.0.113.2" if same_identity == "client" else "203.0.113.1"
    identity = "client-a" if same_identity == "client" else "client-b"
    second_peer = TestClient(client.app, client=(peer_ip, 50001))
    second_peer.portal = client.portal
    _authenticate_client(second_peer, identity)
    chat_clock.advance(0.25)
    rejected = second_peer.post(second_path, json={"message": "again"})
    assert rejected.status_code == 429
    assert rejected.headers["Retry-After"] == "10"
    assert "每 10 秒" in rejected.json()["detail"]
    assert len(client.app.state.container.session_store.list_session_summaries(client_id="client-a")) == 1

    # Rejections must not move the original deadline; retry at exactly 10 seconds.
    chat_clock.advance(9.5)
    almost = second_peer.post(second_path, json={"message": "too early"})
    assert almost.status_code == 429
    assert almost.headers["Retry-After"] == "1"

    chat_clock.advance(0.25)
    accepted = second_peer.post(second_path, json={"message": "after cooldown"})
    assert accepted.status_code == (200 if second_path == "/api/chat" else 202)


def test_forwarding_headers_cannot_bypass_peer_ip_cooldown(tmp_path, chat_clock) -> None:
    client = _build_client(tmp_path, chat_clock=chat_clock)
    _stub_provider_adapter(client)
    _authenticate_client(client, "client-a")
    first = client.post("/api/chat", json={"message": "hello"})
    assert first.status_code == 200
    _authenticate_client(client, "client-b")
    rejected = client.post(
        "/api/chat",
        json={"message": "again"},
        headers={"X-Forwarded-For": "203.0.113.2", "X-Real-IP": "203.0.113.2"},
    )
    assert rejected.status_code == 429
