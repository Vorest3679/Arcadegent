"""Regression tests for P0-1: signed HttpOnly cookie session auth and strict scope isolation."""

from __future__ import annotations

from pathlib import Path

from app.agent.runtime.session_state import (
    AgentSessionState,
    AgentTurn,
    client_can_access,
    client_matches_list_scope,
)
from app.api.client_identity import CLIENT_COOKIE_NAME
from backend.app.tests.integration.support._api_test_support import (
    InMemorySessionStateRepository,
    _authenticate_client,
    _build_client,
    _stub_provider_adapter,
)


def test_session_scope_helpers_reject_none_or_empty() -> None:
    assert client_can_access("owner-a", None) is False
    assert client_can_access("owner-a", "") is False
    assert client_can_access(None, "owner-a") is False
    assert client_can_access(None, None) is False
    assert client_can_access("owner-a", "owner-b") is False
    assert client_can_access("owner-a", "owner-é") is False
    assert client_can_access("owner-a", "owner-a") is True

    assert client_matches_list_scope("owner-a", None) is False
    assert client_matches_list_scope("owner-a", "") is False
    assert client_matches_list_scope(None, "owner-a") is False
    assert client_matches_list_scope(None, None) is False
    assert client_matches_list_scope("owner-a", "owner-b") is False
    assert client_matches_list_scope("owner-a", "owner-é") is False
    assert client_matches_list_scope("owner-a", "owner-a") is True


def test_all_session_and_sse_endpoints_require_signed_cookie(tmp_path: Path, chat_clock) -> None:
    store = InMemorySessionStateRepository()
    store.seed(
        AgentSessionState(
            session_id="s_victim000001",
            client_id="victim-client",
            status="completed",
            turns=[
                AgentTurn(role="user", content="私密聊天内容"),
                AgentTurn(role="assistant", content="私密回复"),
            ],
        )
    )
    store.seed(
        AgentSessionState(
            session_id="s_unowned00001",
            client_id=None,
            status="completed",
            turns=[AgentTurn(role="user", content="历史无主会话")],
        )
    )
    client = _build_client(tmp_path, session_store=store, chat_clock=chat_clock, authenticate_as=None)

    # 1) Unauthenticated requests (even with query/body client_id) must fail with 401.
    assert client.get("/api/chat/sessions").status_code == 401
    assert client.get("/api/chat/sessions", params={"client_id": "victim-client"}).status_code == 401
    assert client.get("/api/chat/sessions/s_victim000001").status_code == 401
    assert client.get("/api/chat/sessions/s_victim000001", params={"client_id": "victim-client"}).status_code == 401
    assert client.delete("/api/chat/sessions/s_victim000001").status_code == 401
    assert client.put("/api/chat/sessions/s_victim000001/pin", json={"pinned": True}).status_code == 401
    assert client.post("/api/chat/sessions/s_victim000001/runs/r_any/cancel").status_code == 401
    assert client.get("/api/stream/s_victim000001", params={"run_id": "r_any"}).status_code == 401
    assert client.post("/api/chat", json={"client_id": "victim-client", "session_id": "s_victim000001", "message": "hi"}).status_code == 401

    # 2) Tampered and non-ASCII cookies must fail cleanly with 401 (never 500 TypeError).
    identity = client.app.state.container.client_identity
    assert identity.verify("c_test.é") is None
    assert identity.verify("c_test.中文签名") is None

    client.cookies.set(CLIENT_COOKIE_NAME, "victim-client.forgedsignature")
    assert client.get("/api/chat/sessions").status_code == 401
    assert client.get("/api/chat/sessions/s_victim000001").status_code == 401
    assert client.get("/api/stream/s_victim000001", params={"run_id": "r_any"}).status_code == 401
    client.cookies.clear()

    # Send raw non-ASCII latin-1 Cookie bytes over ASGI just as an HTTP client/proxy can.
    non_ascii_cookie = [(b"cookie", f"{CLIENT_COOKIE_NAME}=c_test.".encode("ascii") + b"\xe9")]
    assert client.get("/api/chat/sessions", headers=non_ascii_cookie).status_code == 401
    assert client.get("/api/chat/sessions/s_victim000001", headers=non_ascii_cookie).status_code == 401
    assert (
        client.get(
            "/api/stream/s_victim000001",
            params={"run_id": "r_any"},
            headers=non_ascii_cookie,
        ).status_code
        == 401
    )

    # 3) Authenticated attacker cookie cannot access victim or unowned legacy sessions,
    #    even if passing victim's client_id in query/body.
    client.cookies.clear()
    _authenticate_client(client, "attacker-client")
    assert client.get("/api/chat/sessions").json() == []
    assert client.get("/api/chat/sessions", params={"client_id": "victim-client"}).json() == []
    assert client.get("/api/chat/sessions/s_victim000001").status_code == 404
    assert client.get("/api/chat/sessions/s_unowned00001").status_code == 404
    assert client.delete("/api/chat/sessions/s_victim000001").status_code == 404
    assert client.put("/api/chat/sessions/s_victim000001/pin", json={"pinned": True}).status_code == 404
    assert client.post("/api/chat/sessions/s_victim000001/runs/r_any/cancel").status_code == 404
    assert client.get("/api/stream/s_victim000001", params={"run_id": "r_any"}).status_code == 404
    assert (
        client.post(
            "/api/chat",
            json={"client_id": "victim-client", "session_id": "s_victim000001", "message": "inject"},
        ).status_code
        == 404
    )
    chat_clock.advance()
    assert (
        client.post(
            "/api/chat",
            json={"session_id": "s_unowned00001", "message": "claim legacy"},
        ).status_code
        == 404
    )


def test_identity_endpoint_issues_httponly_cookie_and_preserves_existing(tmp_path: Path) -> None:
    client = _build_client(tmp_path, authenticate_as=None)
    _stub_provider_adapter(client)

    issued = client.post("/api/chat/identity")
    assert issued.status_code == 200
    assert issued.json() == {"authenticated": True}
    set_cookie = issued.headers.get("set-cookie", "")
    assert f"{CLIENT_COOKIE_NAME}=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie.lower() or "samesite=lax" in set_cookie.lower()

    first_cookie = client.cookies.get(CLIENT_COOKIE_NAME)
    assert first_cookie is not None

    # Calling identity again preserves the same verified client identity.
    refreshed = client.post("/api/chat/identity")
    assert refreshed.status_code == 200
    assert client.cookies.get(CLIENT_COOKIE_NAME) == first_cookie

    created = client.post("/api/chat", json={"message": "find Gamma"})
    assert created.status_code == 200
    session_id = created.json()["session_id"]
    run_id = created.json()["run_id"]
    assert client.get(f"/api/chat/sessions/{session_id}").status_code == 200
    assert client.get(f"/api/stream/{session_id}", params={"run_id": run_id}).status_code == 200

    # Another browser identity gets 404 on SSE stream even with valid run_id.
    client.cookies.clear()
    _authenticate_client(client, "other-browser")
    assert client.get(f"/api/stream/{session_id}", params={"run_id": run_id}).status_code == 404


def test_dev_supabase_persists_local_session_secret_across_restarts(tmp_path: Path) -> None:
    import json
    import stat

    from app.agent.plugins import CoreConfig
    from app.core.config import Settings
    from app.core.container import build_container
    from app.domain.arcade.plugin import ArcadeConfig

    data_path = tmp_path / "shops.jsonl"
    data_path.write_text(json.dumps({"source": "fixture", "id": 1, "name": "Alpha"}) + "\n", encoding="utf-8")
    mcp_dir = tmp_path / "mcp_empty"
    mcp_dir.mkdir()
    geo_cache = tmp_path / "runtime" / "geo.json"
    plugins = {"core": CoreConfig(), "arcade": ArcadeConfig(mcp_servers_dir=mcp_dir)}

    settings = Settings(
        env="dev",
        data_jsonl_path=data_path,
        arcade_geo_cache_path=geo_cache,
        session_storage="supabase",
        supabase_url="https://fixture.invalid",
        supabase_service_role_key="test-key",
        session_token_secret="",
    )
    first = build_container(settings, plugin_configs=plugins)
    second = build_container(settings, plugin_configs=plugins)

    assert first.client_identity.ephemeral_secret is False
    assert second.client_identity.ephemeral_secret is False
    cookie = first.client_identity.sign("c_existing_user")
    assert second.client_identity.verify(cookie) == "c_existing_user"

    secret_file = geo_cache.parent / ".session_token_secret"
    assert secret_file.exists()
    assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600


def test_prod_supabase_requires_explicit_session_token_secret(tmp_path: Path) -> None:
    import json
    import pytest

    from app.agent.plugins import CoreConfig
    from app.core.config import Settings
    from app.core.container import build_container
    from app.domain.arcade.plugin import ArcadeConfig

    data_path = tmp_path / "shops.jsonl"
    data_path.write_text(json.dumps({"source": "fixture", "id": 1, "name": "Alpha"}) + "\n", encoding="utf-8")
    mcp_dir = tmp_path / "mcp_empty"
    mcp_dir.mkdir()
    plugins = {"core": CoreConfig(), "arcade": ArcadeConfig(mcp_servers_dir=mcp_dir)}

    with pytest.raises(ValueError, match="session_token_secret_required"):
        build_container(
            Settings(
                env="prod",
                data_jsonl_path=data_path,
                arcade_geo_cache_path=tmp_path / "geo.json",
                session_storage="supabase",
                supabase_url="https://fixture.invalid",
                supabase_service_role_key="test-key",
                session_token_secret="",
            ),
            plugin_configs=plugins,
        )

    ok = build_container(
        Settings(
            env="prod",
            data_jsonl_path=data_path,
            arcade_geo_cache_path=tmp_path / "geo.json",
            session_storage="supabase",
            supabase_url="https://fixture.invalid",
            supabase_service_role_key="test-key",
            session_token_secret="explicit-prod-secret-value",
        ),
        plugin_configs=plugins,
    )
    assert ok.client_identity.ephemeral_secret is False
    assert not (tmp_path / ".session_token_secret").exists()


def test_memory_storage_does_not_write_local_secret_file(tmp_path: Path) -> None:
    import json

    from app.agent.plugins import CoreConfig
    from app.core.config import Settings
    from app.core.container import build_container
    from app.domain.arcade.plugin import ArcadeConfig

    data_path = tmp_path / "shops.jsonl"
    data_path.write_text(json.dumps({"source": "fixture", "id": 1, "name": "Alpha"}) + "\n", encoding="utf-8")
    mcp_dir = tmp_path / "mcp_empty"
    mcp_dir.mkdir()
    plugins = {"core": CoreConfig(), "arcade": ArcadeConfig(mcp_servers_dir=mcp_dir)}

    container = build_container(
        Settings(
            env="dev",
            data_jsonl_path=data_path,
            arcade_geo_cache_path=tmp_path / "geo.json",
            session_storage="memory",
            session_token_secret="",
        ),
        plugin_configs=plugins,
    )
    assert container.client_identity.ephemeral_secret is True
    assert not (tmp_path / ".session_token_secret").exists()
