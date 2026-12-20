"""Unit tests for Public Chat API auth, ApiKeyLease, DeepSeek preflight, and projections."""

from __future__ import annotations

import asyncio
import json
import pickle
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.agent.llm.llm_config import LLMConfig
from app.agent.llm.provider_adapter import (
    DEFAULT_FALLBACK_CONTEXT_WINDOW_TOKENS,
    ModelResponse,
    ProviderAdapter,
)
from app.agent.plugins import CoreConfig
from app.agent.tools.mcp_gateway import MCPToolGateway
from app.core.config import Settings
from app.core.container import build_container
from app.domain.arcade.plugin import ArcadeConfig
from app.infra.db.local.session_store import InMemorySessionStateRepository
from app.protocol.messages import ArcadeShopSummaryDto, ArcadeTitleSummaryDto
from app.services.chat.chat_public_projection import (
    PUBLIC_USAGE_INTERNAL_EVENT,
    classify_model_error,
    format_open_hours,
    project_public_shop,
    project_stream_event,
)
from app.services.security.public_api_auth import (
    DEEPSEEK_MODELS_URL,
    ApiKeyLease,
    InvalidPublicApiKeyError,
    PublicApiAuthService,
    PublicApiDisabledError,
    PublicApiUpstreamUnavailableError,
    default_deepseek_models_preflight,
)
from app.session.events import ControlEvent, RunEvent
from app.session.run_log import StreamEvent

CANARY_KEY = "sk-canary-unit-secret-1234567890"


def test_api_key_lease_redacts_forbids_serialization_and_revokes() -> None:
    lease = ApiKeyLease(CANARY_KEY)
    assert lease.active is True
    assert lease.get_secret() == CANARY_KEY
    assert lease.get_secret_or_none() == CANARY_KEY
    assert repr(lease) == "<redacted>"
    assert str(lease) == "<redacted>"
    assert CANARY_KEY not in repr(lease)

    with pytest.raises(TypeError):
        pickle.dumps(lease)

    lease.revoke()
    assert lease.active is False
    assert lease.get_secret_or_none() is None
    with pytest.raises(RuntimeError, match="api_key_lease_revoked"):
        lease.get_secret()


def test_llm_config_repr_redacts_api_key() -> None:
    cfg = LLMConfig(
        api_key=CANARY_KEY,
        base_url="https://api.deepseek.com",
        model="deepseek-flash",
        timeout_seconds=10.0,
        temperature=0.2,
        max_tokens=1024,
    )
    assert CANARY_KEY not in repr(cfg)


def test_auth_service_bearer_parsing_and_principal_derivation() -> None:
    auth = PublicApiAuthService(enabled=True, principal_pepper="unit-pepper-secret")
    assert auth.ephemeral_pepper is False

    principal_a = auth.authenticate_read(f"Bearer {CANARY_KEY}")
    principal_a_again = auth.authenticate_read(f"bearer {CANARY_KEY}")
    principal_b = auth.authenticate_read("Bearer sk-different-valid-key-999999")

    assert principal_a == principal_a_again
    assert principal_a != principal_b
    assert principal_a.startswith("k_")
    assert len(principal_a) == 34
    assert CANARY_KEY not in principal_a

    for bad in (
        None,
        "",
        "Basic dXNlcjpwYXNz",
        "Bearer",
        "Bearer not-sk-prefix-123456",
        "Bearer sk-short",
        "Bearer sk-has space 123456",
        "Bearer sk-newline\n123456789",
    ):
        with pytest.raises(InvalidPublicApiKeyError):
            auth.authenticate_read(bad)

    disabled = PublicApiAuthService(enabled=False, principal_pepper="unit-pepper")
    with pytest.raises(PublicApiDisabledError):
        disabled.authenticate_read(f"Bearer {CANARY_KEY}")


def test_preflight_cache_stores_only_principal_and_respects_ttl() -> None:
    now = [100.0]
    calls: list[str] = []

    async def fake_preflight(secret: str, timeout: float) -> None:
        calls.append(secret)

    auth = PublicApiAuthService(
        enabled=True,
        principal_pepper="pepper",
        preflight_cache_seconds=30.0,
        preflight_fn=fake_preflight,
        clock=lambda: now[0],
    )

    principal, lease1 = auth.authenticate_for_chat(f"Bearer {CANARY_KEY}")
    asyncio.run(auth.verify_lease(principal, lease1))
    assert len(calls) == 1
    assert CANARY_KEY not in str(auth._preflight_cache)
    assert principal in auth._preflight_cache

    # Within TTL: cache hit, no upstream call.
    now[0] = 120.0
    _, lease2 = auth.authenticate_for_chat(f"Bearer {CANARY_KEY}")
    asyncio.run(auth.verify_lease(principal, lease2))
    assert len(calls) == 1

    # Explicit invalidation forces re-check.
    auth.invalidate_principal(principal)
    _, lease3 = auth.authenticate_for_chat(f"Bearer {CANARY_KEY}")
    asyncio.run(auth.verify_lease(principal, lease3))
    assert len(calls) == 2

    # After TTL expires: re-checks upstream.
    now[0] = 200.0
    _, lease4 = auth.authenticate_for_chat(f"Bearer {CANARY_KEY}")
    asyncio.run(auth.verify_lease(principal, lease4))
    assert len(calls) == 3


def test_preflight_failure_revokes_lease_and_evicts_cache() -> None:
    async def reject_key(secret: str, timeout: float) -> None:
        raise InvalidPublicApiKeyError()

    auth = PublicApiAuthService(
        enabled=True,
        principal_pepper="pepper",
        preflight_fn=reject_key,
    )
    principal, lease = auth.authenticate_for_chat(f"Bearer {CANARY_KEY}")
    with pytest.raises(InvalidPublicApiKeyError):
        asyncio.run(auth.verify_lease(principal, lease))
    assert lease.active is False
    assert principal not in auth._preflight_cache


def test_default_deepseek_models_preflight_status_and_no_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def make_client(
        status_code: int,
        *,
        body: dict[str, Any] | None = None,
        raise_exc: Exception | None = None,
    ):
        class _FakeClient:
            def __init__(self, *, timeout: float, follow_redirects: bool) -> None:
                seen["timeout"] = timeout
                seen["follow_redirects"] = follow_redirects

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url: str, headers: dict[str, str]):
                seen["url"] = url
                seen["headers"] = headers
                if raise_exc is not None:
                    raise raise_exc
                return httpx.Response(
                    status_code=status_code,
                    text=json.dumps(body) if body is not None else "",
                )

        return _FakeClient

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        make_client(200, body={"data": [{"id": "deepseek-flash", "context_window": 1048576}]}),
    )
    discovered = asyncio.run(default_deepseek_models_preflight(CANARY_KEY, 4.0))
    assert discovered == 1048576
    assert seen["url"] == DEEPSEEK_MODELS_URL
    assert seen["follow_redirects"] is False
    assert seen["headers"]["Authorization"] == f"Bearer {CANARY_KEY}"

    monkeypatch.setattr(httpx, "AsyncClient", make_client(401))
    with pytest.raises(InvalidPublicApiKeyError):
        asyncio.run(default_deepseek_models_preflight(CANARY_KEY, 4.0))

    monkeypatch.setattr(httpx, "AsyncClient", make_client(302))
    with pytest.raises(PublicApiUpstreamUnavailableError):
        asyncio.run(default_deepseek_models_preflight(CANARY_KEY, 4.0))

    monkeypatch.setattr(httpx, "AsyncClient", make_client(500, raise_exc=httpx.ReadTimeout("timeout")))
    with pytest.raises(PublicApiUpstreamUnavailableError):
        asyncio.run(default_deepseek_models_preflight(CANARY_KEY, 4.0))


def test_settings_validates_public_api_env_and_defaults_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PUBLIC_API_ENABLED", raising=False)
    assert Settings().public_api_enabled is False
    assert Settings.from_env().public_api_enabled is False
    assert PublicApiAuthService().enabled is False

    monkeypatch.setenv("PUBLIC_API_ENABLED", "true")
    monkeypatch.setenv("PUBLIC_API_PRINCIPAL_PEPPER", "stable-pepper")
    monkeypatch.setenv("PUBLIC_API_REQUESTS_PER_MINUTE", "25")
    monkeypatch.setenv("PUBLIC_API_SYNC_TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("PUBLIC_API_PREFLIGHT_CACHE_SECONDS", "0")
    loaded = Settings.from_env()
    assert loaded.public_api_enabled is True
    assert loaded.public_api_principal_pepper == "stable-pepper"
    assert loaded.public_api_requests_per_minute == 25
    assert loaded.public_api_sync_timeout_seconds == 45.0
    assert loaded.public_api_preflight_cache_seconds == 0.0

    monkeypatch.setenv("PUBLIC_API_REQUESTS_PER_MINUTE", "0")
    with pytest.raises(ValueError, match="invalid_public_api_limits"):
        Settings.from_env()


def test_prod_startup_fails_fast_when_public_api_enabled_without_pepper(tmp_path: Path) -> None:
    data_path = tmp_path / "shops.jsonl"
    data_path.write_text("", encoding="utf-8")

    # Production + PUBLIC_API_ENABLED=true + missing pepper -> fail fast.
    prod_bad = Settings(
        env="prod",
        arcade_data_source="jsonl",
        data_jsonl_path=data_path,
        session_storage="memory",
        public_api_enabled=True,
        public_api_principal_pepper="",
    )
    with pytest.raises(ValueError, match="public_api_principal_pepper_required"):
        build_container(
            prod_bad,
            plugin_configs={"core": CoreConfig(), "arcade": ArcadeConfig()},
            session_store=InMemorySessionStateRepository(),
            mcp_tool_gateway=MCPToolGateway(servers=[]),
        )

    # Production + PUBLIC_API_ENABLED=false -> allowed without pepper.
    prod_disabled = Settings(
        env="prod",
        arcade_data_source="jsonl",
        data_jsonl_path=data_path,
        session_storage="memory",
        public_api_enabled=False,
        public_api_principal_pepper="",
    )
    container_disabled = build_container(
        prod_disabled,
        plugin_configs={"core": CoreConfig(), "arcade": ArcadeConfig()},
        session_store=InMemorySessionStateRepository(),
        mcp_tool_gateway=MCPToolGateway(servers=[]),
    )
    assert container_disabled.public_api_auth.enabled is False

    # Production + PUBLIC_API_ENABLED=true + explicit pepper -> allowed.
    prod_ok = Settings(
        env="prod",
        arcade_data_source="jsonl",
        data_jsonl_path=data_path,
        session_storage="memory",
        public_api_enabled=True,
        public_api_principal_pepper="prod-strong-pepper-secret",
    )
    container_ok = build_container(
        prod_ok,
        plugin_configs={"core": CoreConfig(), "arcade": ArcadeConfig()},
        session_store=InMemorySessionStateRepository(),
        mcp_tool_gateway=MCPToolGateway(servers=[]),
    )
    assert container_ok.public_api_auth.enabled is True
    assert container_ok.public_api_auth.ephemeral_pepper is False


def test_provider_adapter_structured_http_status_and_on_response_exception_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = LLMConfig(
        api_key=CANARY_KEY,
        base_url="https://api.deepseek.com",
        model="deepseek-flash",
        timeout_seconds=5.0,
        temperature=0.2,
        max_tokens=128,
        context_window_tokens=DEFAULT_FALLBACK_CONTEXT_WINDOW_TOKENS,
    )

    # Throwing on_response callback must not break a successful response.
    def exploding_callback(_response: ModelResponse) -> None:
        raise RuntimeError("callback boom")

    adapter = ProviderAdapter(cfg, on_response=exploding_callback)
    finished = adapter._finish_response(
        ModelResponse(text="ok", status="completed"),
        0.0,
        "chat_completions",
    )
    assert finished.text == "ok"
    assert finished.error is None

    # _post_json attaches structured status_code on HTTPStatusError.
    class _FailingClient:
        def __init__(self, *, timeout: float, follow_redirects: bool) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, endpoint: str, json: dict[str, Any], headers: dict[str, str]):
            req = httpx.Request("POST", endpoint)
            return httpx.Response(status_code=402, request=req, text="insufficient balance")

    monkeypatch.setattr(httpx, "AsyncClient", _FailingClient)
    decoded, err = asyncio.run(adapter._post_json(endpoint="https://api.deepseek.com/chat/completions", payload={}))
    assert decoded is None
    assert isinstance(err, dict)
    assert err["type"] == "http_error"
    assert err["status_code"] == 402


def test_projection_error_classification_and_stream_whitelist() -> None:
    # Relies on structured status_code, not fragile message wording.
    err_401 = classify_model_error({"type": "http_error", "status_code": 401, "message": "raw_secret"})
    assert err_401.code == "invalid_api_key"
    assert "raw_secret" not in err_401.message

    assert classify_model_error({"type": "http_error", "status_code": 403, "message": "forbidden"}).code == "invalid_api_key"
    assert classify_model_error({"type": "http_error", "status_code": 402, "message": "pay"}).code == "llm_insufficient_balance"
    assert classify_model_error({"type": "http_error", "status_code": 429, "message": "slow"}).code == "llm_rate_limited"
    assert classify_model_error({"type": "provider_not_configured", "message": "missing"}).code == "provider_not_configured"
    assert classify_model_error({"type": "timeout_error", "message": "timed out"}).code == "model_error"

    tool_evt = project_stream_event(
        StreamEvent(
            id=2,
            session_id="s_1",
            run_id="r_1",
            kind="event",
            event=RunEvent.TOOL_FAILED,
            data={
                "tool": "db_query_tool",
                "call_id": "c_1",
                "active_subagent": "search_worker",
                "worker_run_id": "w_internal",
                "error": "SECRET_RAW_SQL_ERROR",
                "arguments": {"secret": "arg"},
            },
        )
    )
    assert tool_evt is not None
    assert tool_evt.event == "tool"
    assert tool_evt.data == {
        "call_id": "c_1",
        "name": "db_query_tool",
        "agent": "search_worker",
        "status": "failed",
    }

    usage_evt = project_stream_event(
        StreamEvent(
            id=3,
            session_id="s_1",
            run_id="r_1",
            kind="event",
            event=PUBLIC_USAGE_INTERNAL_EVENT,
            data={"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150, "cache_hit_tokens": 20, "calls": 1},
        )
    )
    assert usage_evt is not None
    assert usage_evt.event == "usage"
    assert usage_evt.data["total_tokens"] == 150

    reset_evt = project_stream_event(
        StreamEvent(id=0, session_id="s_1", run_id="r_1", kind="control", event=ControlEvent.STREAM_RESET, data={"head_id": 99})
    )
    assert reset_evt is not None
    assert reset_evt.event == "reset"
    assert reset_evt.data["head_id"] == 99

    for internal_event in (
        RunEvent.SESSION_STARTED,
        RunEvent.SUBAGENT_CHANGED,
        RunEvent.WORKER_STARTED,
        RunEvent.WORKER_COMPLETED,
        RunEvent.CONTEXT_COMPACTION_STARTED,
        RunEvent.SESSION_FAILED,
        "domain.arcade.results_ready",
        "navigation.route_ready",
    ):
        assert (
            project_stream_event(
                StreamEvent(id=4, session_id="s_1", run_id="r_1", kind="event", event=internal_event, data={"x": 1})
            )
            is None
        )


def test_public_shop_projection_and_open_hours_formatting() -> None:
    assert format_open_hours(10, 26) == "10:00-次日02:00"
    assert format_open_hours(10, 22.5) == "10:00-22:30"
    assert format_open_hours(None, None) is None

    full = ArcadeShopSummaryDto(
        id=1,
        source="bemanicn",
        name="街机烈火",
        name_pinyin="liehuo",
        address="江宁路77号",
        province_code="310000000000",
        province_name="上海市",
        city_code="310100000000",
        city_name="上海市",
        county_code="310106000000",
        county_name="静安区",
        status=1,
        type=1,
        pay_type=4,
        locked=1,
        ea_status=1,
        price="1",
        start_time=10,
        end_time=26,
        fav_count=490,
        arcade_count=1,
        titles=[ArcadeTitleSummaryDto(title_name="maimai DX", quantity=9)],
        distance_m=430,
    )
    compact = project_public_shop(full).model_dump(mode="json")
    assert set(compact.keys()) == {
        "id",
        "name",
        "address",
        "county_name",
        "titles",
        "price",
        "open_hours",
        "distance_m",
        "geo",
    }
    assert compact["open_hours"] == "10:00-次日02:00"
    assert compact["price"] == "1"
    assert compact["distance_m"] == 430
