"""Tests for ProviderPolicy, OpenCode Go adapter, concurrency isolation, and upstream error logging."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import io
import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.agent.context.assembler import ContextAssembler
from app.agent.context.compaction import ContextCompactor
from app.agent.context.prompt_loader import PromptLoader
from app.agent.context.renderer import ContextRenderer
from app.agent.llm.llm_config import LLMConfig
from app.agent.llm.model_gateway import ThinkRequest
from app.agent.llm.provider_adapter import ProviderAdapter
from app.agent.llm.provider_policy import ProviderPolicy, resolve_policy_headers
from app.agent.runtime.session_state import AgentSessionState, AgentTurn
from app.agent.subagents.roster import AgentDefinition
from app.core.config import Settings
from app.core.container import build_container
from app.infra.db.local import InMemorySessionStateRepository
from app.infra.llm.opencode import (
    OPENCODE_SESSION_HEADER,
    OpenCodePolicy,
    is_opencode_go_url,
)
from app.infra.llm.policies import resolve_provider_policy
from app.infra.observability.logger import PrivacyFormatter, log_ref
from app.protocol.messages import ChatRequest

REAL_ASYNC_CLIENT = httpx.AsyncClient


def _install_transport(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs),
    )


def _llm_config(
    *,
    base_url: str = "https://opencode.ai/inference/go/openai/v1",
    model: str = "deepseek-v4.1-flash",
    stream: bool = False,
    api_mode: str = "chat_completions",
    auth_header: str = "Authorization",
) -> LLMConfig:
    return LLMConfig(
        api_key="synthetic-test-key",
        base_url=base_url,
        model=model,
        timeout_seconds=5.0,
        temperature=0.2,
        max_tokens=128,
        stream=stream,
        api_mode=api_mode,
        auth_header=auth_header,
    )


def _sse_body(*chunks: dict[str, Any] | str) -> bytes:
    lines = [
        item if isinstance(item, str) else "data: " + json.dumps(item, ensure_ascii=False)
        for item in chunks
    ]
    return ("\n\n".join(lines) + "\n\n").encode("utf-8")


@contextmanager
def _capture_logs(logger_name: str, *, level: int = logging.INFO):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(PrivacyFormatter("%(levelname)s | %(message)s"))
    target = logging.getLogger(logger_name)
    previous_level = target.level
    target.addHandler(handler)
    target.setLevel(level)
    try:
        yield stream
    finally:
        target.removeHandler(handler)
        target.setLevel(previous_level)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://opencode.ai/inference/go", True),
        ("https://opencode.ai/inference/go/", True),
        ("https://opencode.ai/inference/go/v1", True),
        ("https://opencode.ai/inference/go/openai/v1", True),
        ("https://opencode.ai/inference/go/openai/v1/", True),
        ("https://opencode.ai/zen/go", True),
        ("https://opencode.ai/zen/go/v1", True),
        ("https://opencode.ai/zen/go/openai/v1", True),
        ("HTTPS://OPENCODE.AI/inference/go/openai/v1", True),
        ("https://opencode.ai:443/inference/go/openai/v1", True),
        ("http://opencode.ai/inference/go/openai/v1", False),
        ("https://opencode.ai:8443/inference/go/openai/v1", False),
        ("https://opencode.ai/inference/v1", False),
        ("https://opencode.ai/zen/v1", False),
        ("https://opencode.ai/inference/gopher/v1", False),
        ("https://evil-opencode.ai/inference/go/openai/v1", False),
        ("https://opencode.ai.evil.com/inference/go/openai/v1", False),
        ("https://user:pass@opencode.ai/inference/go/openai/v1", False),
        ("https://api.deepseek.com", False),
        ("https://api.openai.com/v1", False),
        ("", False),
        ("https://opencode.ai/inference/go/openai/v1 extra", False),
    ],
)
def test_is_opencode_go_url_matches_only_official_https_endpoints(url: str, expected: bool) -> None:
    assert is_opencode_go_url(url) is expected


def test_opencode_policy_derives_stable_anonymous_session_tokens() -> None:
    policy_a = OpenCodePolicy(secret="test-secret-alpha")
    policy_a_restarted = OpenCodePolicy(secret="test-secret-alpha")
    policy_b = OpenCodePolicy(secret="test-secret-beta")

    assert isinstance(policy_a, ProviderPolicy)

    headers_1 = policy_a.request_headers(session_id="s_internal_123")
    headers_2 = policy_a.request_headers(session_id="s_internal_123")
    headers_restarted = policy_a_restarted.request_headers(session_id="s_internal_123")
    headers_other_session = policy_a.request_headers(session_id="s_internal_456")
    headers_other_secret = policy_b.request_headers(session_id="s_internal_123")

    token_1 = headers_1[OPENCODE_SESSION_HEADER]
    assert token_1 == headers_2[OPENCODE_SESSION_HEADER]
    assert token_1 == headers_restarted[OPENCODE_SESSION_HEADER]
    assert token_1.startswith("ses_")
    assert "s_internal_123" not in token_1
    assert token_1 != headers_other_session[OPENCODE_SESSION_HEADER]
    assert token_1 != headers_other_secret[OPENCODE_SESSION_HEADER]


def test_opencode_policy_generates_fresh_ephemeral_token_without_session_id() -> None:
    policy = OpenCodePolicy(secret="test-secret")

    first = policy.request_headers(session_id=None)[OPENCODE_SESSION_HEADER]
    second = policy.request_headers(session_id="   ")[OPENCODE_SESSION_HEADER]

    assert first.startswith("ses_")
    assert second.startswith("ses_")
    assert first != second


@pytest.mark.parametrize(
    "forbidden_header",
    [
        "Authorization",
        "authorization",
        "Proxy-Authorization",
        "Cookie",
        "X-Api-Key",
        "Api-Key",
        "Content-Type",
        "Accept",
        "Host",
        "X-Custom-Auth",
    ],
)
def test_resolve_policy_headers_blocks_protected_and_auth_headers(forbidden_header: str) -> None:
    class _BadPolicy:
        def request_headers(self, *, session_id: str | None) -> dict[str, str]:
            _ = session_id
            return {forbidden_header: "injected-value"}

    with pytest.raises(ValueError, match="protected header"):
        resolve_policy_headers(_BadPolicy(), session_id="s_1", auth_header="X-Custom-Auth")


@pytest.mark.parametrize(
    "bad_headers",
    [
        {"X-Bad Name": "value"},
        {"X-Valid": "line1\r\nAuthorization: Bearer evil"},
        {"X-Valid": "value\x00null"},
        {"X-Valid": "   "},
        {"X-Dup": "a", "x-dup": "b"},
    ],
)
def test_resolve_policy_headers_rejects_malformed_or_duplicate_headers(bad_headers: dict[str, str]) -> None:
    class _BadPolicy:
        def request_headers(self, *, session_id: str | None) -> dict[str, str]:
            _ = session_id
            return bad_headers

    with pytest.raises(ValueError):
        resolve_policy_headers(_BadPolicy(), session_id="s_1")


def test_forbidden_policy_header_fails_before_http_request(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    class _OverrideAuthPolicy:
        def request_headers(self, *, session_id: str | None) -> dict[str, str]:
            _ = session_id
            return {"Authorization": "Bearer stolen"}

    _install_transport(monkeypatch, handler)
    for stream in (False, True):
        adapter = ProviderAdapter(_llm_config(stream=stream), policy=_OverrideAuthPolicy())
        response = asyncio.run(
            adapter.complete(
                instructions="sys",
                messages=[{"role": "user", "content": "hi"}],
                tools=[],
                session_id="s_1",
            )
        )
        assert response.status == "failed"
        assert response.error is not None
        assert response.error["type"] == "provider_error"
    assert called is False


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("protocol", ["chat_completions", "responses"])
def test_provider_adapter_injects_opencode_session_for_stream_and_non_stream(
    monkeypatch: pytest.MonkeyPatch,
    stream: bool,
    protocol: str,
) -> None:
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "deepseek-v4.1-flash", "context_window": 131072}]})
        if stream:
            if protocol == "chat_completions":
                body = _sse_body(
                    {"id": "c1", "model": "deepseek-v4.1-flash", "choices": [{"delta": {"content": "ok"}, "finish_reason": None}]},
                    {"id": "c1", "choices": [{"delta": {}, "finish_reason": "stop"}]},
                    "data: [DONE]",
                )
            else:
                body = _sse_body(
                    {"type": "response.output_text.delta", "output_index": 0, "delta": "ok"},
                    {
                        "type": "response.completed",
                        "response": {
                            "id": "r1",
                            "model": "deepseek-v4.1-flash",
                            "status": "completed",
                            "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
                        },
                    },
                )
            return httpx.Response(200, content=body)
        if protocol == "chat_completions":
            return httpx.Response(
                200,
                json={
                    "id": "c1",
                    "model": "deepseek-v4.1-flash",
                    "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                },
            )
        return httpx.Response(
            200,
            json={"id": "r1", "model": "deepseek-v4.1-flash", "status": "completed", "output_text": "ok"},
        )

    _install_transport(monkeypatch, handler)
    policy = OpenCodePolicy(secret="stable-test-secret")
    adapter = ProviderAdapter(_llm_config(stream=stream, api_mode=protocol), policy=policy)

    async def run() -> tuple[Any, Any]:
        await adapter.refresh_model_metadata()
        first = await adapter.complete(
            instructions="sys",
            messages=[{"role": "user", "content": "turn 1"}],
            tools=[],
            session_id="s_same_session",
        )
        second = await adapter.complete(
            instructions="sys",
            messages=[{"role": "user", "content": "turn 2"}],
            tools=[],
            session_id="s_same_session",
        )
        return first, second

    first, second = asyncio.run(run())
    assert first.text == "ok" and first.error is None
    assert second.text == "ok" and second.error is None
    assert len(seen_headers) == 3

    models_headers, req1_headers, req2_headers = seen_headers
    assert OPENCODE_SESSION_HEADER not in models_headers
    assert req1_headers["authorization"] == "Bearer synthetic-test-key"
    expected_token = policy.session_token("s_same_session")
    assert req1_headers[OPENCODE_SESSION_HEADER] == expected_token
    assert req2_headers[OPENCODE_SESSION_HEADER] == expected_token
    assert "s_same_session" not in expected_token


def test_concurrent_sessions_never_cross_contaminate_opencode_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict[str, str] = {}

    async def run() -> None:
        both_started = asyncio.Event()
        arrived = 0

        async def handler(request: httpx.Request) -> httpx.Response:
            nonlocal arrived
            payload = json.loads(request.content)
            user_tag = payload["messages"][-1]["content"]
            observed[user_tag] = request.headers.get(OPENCODE_SESSION_HEADER, "")
            arrived += 1
            if arrived == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=2.0)
            return httpx.Response(
                200,
                json={
                    "id": f"c_{user_tag}",
                    "model": "deepseek-v4.1-flash",
                    "choices": [{"message": {"role": "assistant", "content": user_tag}, "finish_reason": "stop"}],
                },
            )

        _install_transport(monkeypatch, handler)
        policy = OpenCodePolicy(secret="concurrent-secret")
        shared_adapter = ProviderAdapter(_llm_config(stream=False), policy=policy)

        res_a, res_b = await asyncio.gather(
            shared_adapter.complete(
                instructions="sys",
                messages=[{"role": "user", "content": "msg-A"}],
                tools=[],
                session_id="session-A",
            ),
            shared_adapter.complete(
                instructions="sys",
                messages=[{"role": "user", "content": "msg-B"}],
                tools=[],
                session_id="session-B",
            ),
        )
        assert res_a.text == "msg-A"
        assert res_b.text == "msg-B"
        assert observed["msg-A"] == policy.session_token("session-A")
        assert observed["msg-B"] == policy.session_token("session-B")
        assert observed["msg-A"] != observed["msg-B"]

    asyncio.run(run())


def test_compaction_and_toolless_retry_carry_same_opencode_session_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_session_headers: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_session_headers.append(request.headers.get(OPENCODE_SESSION_HEADER, ""))
        if len(seen_session_headers) == 1:
            return httpx.Response(
                200,
                json={
                    "id": "cmp-1",
                    "model": "deepseek-v4.1-flash",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {"name": "echo", "arguments": "{}"},
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "cmp-2",
                "model": "deepseek-v4.1-flash",
                "choices": [{"message": {"role": "assistant", "content": "压缩摘要"}, "finish_reason": "stop"}],
            },
        )

    class _Loader(PromptLoader):
        def base_prompt(self) -> str:
            return "base"

        def agent_prompt(self, subagent: AgentDefinition) -> str:
            _ = subagent
            return "agent"

    _install_transport(monkeypatch, handler)
    policy = OpenCodePolicy(secret="compaction-secret")
    adapter = ProviderAdapter(_llm_config(stream=False), policy=policy)
    compactor = ContextCompactor(
        provider_adapter=adapter,
        context_renderer=ContextRenderer(),
        session_store=InMemorySessionStateRepository(),
        context_window_tokens=1000,
        threshold_ratio=0.85,
    )
    profile = AgentDefinition(name="main_agent", prompt="main.md", role="entry", allowed_tools=[])
    state = AgentSessionState(
        session_id="s_compaction_99",
        active_subagent="main_agent",
        turns=[
            AgentTurn(role="user", content="请帮我查上海机厅"),
            AgentTurn(
                role="assistant",
                content="",
                payload={"model": {"usage": {"input_tokens": 900, "output_tokens": 20}}},
            ),
            AgentTurn(role="assistant", content="已查到多家机厅。", payload={"final": True}),
        ],
    )
    context = ContextAssembler(prompt_loader=_Loader()).build(
        session_state=state,
        request=None,
        subagent=profile,
    )
    req = ThinkRequest(
        instructions=context.instructions,
        messages=context.messages,
        tools=[{"type": "function", "function": {"name": "echo", "parameters": {"type": "object"}}}],
    )

    async def run() -> bool:
        trigger = await compactor.check_threshold(state=state, request=req)
        assert trigger is not None
        return await compactor.compact(state=state, request=req, trigger=trigger)

    assert asyncio.run(run()) is True
    expected = policy.session_token("s_compaction_99")
    assert seen_session_headers == [expected, expected]


@pytest.mark.parametrize(
    ("status_code", "body", "expected_category", "expected_retryable", "expected_upstream_code"),
    [
        (
            400,
            {"type": "error", "error": {"type": "MissingSessionID", "message": "secret prompt echo"}},
            "invalid_request",
            False,
            "MissingSessionID",
        ),
        (
            401,
            {"error": {"code": "invalid_api_key", "message": "sk-secret-key"}},
            "authentication",
            False,
            "invalid_api_key",
        ),
        (
            402,
            {"error": {"code": "insufficient_quota", "message": "balance low"}},
            "insufficient_balance",
            False,
            "insufficient_quota",
        ),
        (
            429,
            {"error": {"code": "rate_limit_exceeded", "message": "too fast"}},
            "rate_limited",
            True,
            "rate_limit_exceeded",
        ),
        (
            503,
            {"error": {"type": "overloaded_error", "message": "try again"}},
            "upstream_server_error",
            True,
            "overloaded_error",
        ),
    ],
)
def test_upstream_http_errors_classify_and_redact_logs(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    body: dict[str, Any],
    expected_category: str,
    expected_retryable: bool,
    expected_upstream_code: str,
) -> None:
    secret_message = body["error"]["message"]
    _install_transport(monkeypatch, lambda request: httpx.Response(status_code, json=body))
    adapter = ProviderAdapter(_llm_config(stream=False))

    with _capture_logs("app.agent.llm.provider_adapter", level=logging.INFO) as stream:
        response = asyncio.run(
            adapter.complete(
                instructions="sys",
                messages=[{"role": "user", "content": "hi"}],
                tools=[],
                session_id="s_err_test",
            )
        )

    assert response.status == "failed"
    assert response.error is not None
    assert response.error["type"] == "http_error"
    assert response.error["status_code"] == status_code
    assert response.error["category"] == expected_category
    assert response.error["retryable"] is expected_retryable
    assert response.error["upstream_code"] == expected_upstream_code
    assert response.error["message"] == f"http_error status={status_code}"
    assert secret_message not in str(response.error)

    log_output = stream.getvalue()
    assert secret_message not in log_output
    assert "s_err_test" not in log_output
    assert f"session_ref={log_ref('s_err_test')}" in log_output
    assert "llm.error" in log_output
    assert f"status_code={status_code}" in log_output
    assert f"category={expected_category}" in log_output
    assert f"upstream_code={expected_upstream_code}" in log_output


@pytest.mark.parametrize("stream", [False, True])
def test_unknown_upstream_error_code_is_excluded_from_error_object_and_hashed_in_logs(
    monkeypatch: pytest.MonkeyPatch,
    stream: bool,
) -> None:
    secret_code = "SecretCustomCode_991"
    _install_transport(
        monkeypatch,
        lambda request: httpx.Response(
            400,
            json={"error": {"code": secret_code, "message": "secret body text"}},
        ),
    )
    adapter = ProviderAdapter(_llm_config(stream=stream))

    with _capture_logs("app.agent.llm.provider_adapter", level=logging.WARNING) as log_stream:
        response = asyncio.run(
            adapter.complete(instructions="sys", messages=[{"role": "user", "content": "hi"}], tools=[])
        )

    assert response.status == "failed"
    assert response.error is not None
    assert "upstream_code" not in response.error
    assert secret_code not in json.dumps(response.error, ensure_ascii=False)
    assert "secret body text" not in json.dumps(response.error, ensure_ascii=False)

    log_output = log_stream.getvalue()
    assert secret_code not in log_output
    assert "secret body text" not in log_output
    assert f"upstream_code=ref:{log_ref(secret_code)}" in log_output


def test_unknown_upstream_error_code_never_leaks_into_sse_events(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    secret_code = "SecretTenantToken_774"
    _install_transport(
        monkeypatch,
        lambda request: httpx.Response(
            400,
            json={"error": {"code": secret_code, "message": "secret upstream detail"}},
        ),
    )
    data_jsonl = tmp_path / "arcades.jsonl"
    data_jsonl.write_text("", encoding="utf-8")
    settings = Settings(
        env="test",
        arcade_data_source="jsonl",
        data_jsonl_path=data_jsonl,
        session_storage="memory",
        llm_api_key="synthetic-test-key",
        llm_base_url="https://opencode.ai/inference/go/openai/v1",
        llm_model="deepseek-v4.1-flash",
        llm_stream=True,
        amap_api_key="",
        web_fetch_enabled=False,
        web_search_enabled=False,
    )
    container = build_container(settings)

    async def run() -> list[dict[str, Any]]:
        normalized, record = await container.chat_runs.dispatch(
            ChatRequest(
                session_id="s_sse_err_check",
                client_id="client_sse_err_check",
                message="hello",
            )
        )
        serialized: list[dict[str, Any]] = []
        async for item in container.run_log.subscribe(
            normalized.session_id,
            record.run_id,
            after_id=None,
            heartbeat_seconds=1.0,
        ):
            event_name = getattr(item, "event", None)
            if event_name:
                serialized.append({"event": event_name, "data": getattr(item, "data", {})})
        await container.run_manager.wait(normalized.session_id, record.run_id, timeout=10.0)
        return serialized

    sse_events = asyncio.run(run())
    failed_events = [ev for ev in sse_events if ev["event"] == "session.failed"]
    assert failed_events
    dumped = json.dumps(sse_events, ensure_ascii=False)
    assert secret_code not in dumped
    assert "secret upstream detail" not in dumped
    assert "upstream_code" not in failed_events[-1]["data"]["model_error"]


def test_container_wires_opencode_policy_only_for_opencode_go(tmp_path: Path) -> None:
    data_jsonl = tmp_path / "arcades.jsonl"
    data_jsonl.write_text("", encoding="utf-8")

    opencode_settings = Settings(
        env="test",
        arcade_data_source="jsonl",
        data_jsonl_path=data_jsonl,
        session_storage="memory",
        llm_api_key="synthetic-test-key",
        llm_base_url="https://opencode.ai/inference/go/openai/v1",
        llm_model="deepseek-v4.1-flash",
        session_token_secret="container-secret",
        amap_api_key="",
        web_fetch_enabled=False,
        web_search_enabled=False,
    )
    opencode_container = build_container(opencode_settings)
    assert isinstance(opencode_container.react_runtime._provider_adapter._policy, OpenCodePolicy)

    deepseek_settings = Settings(
        env="test",
        arcade_data_source="jsonl",
        data_jsonl_path=data_jsonl,
        session_storage="memory",
        llm_api_key="synthetic-test-key",
        llm_base_url="https://api.deepseek.com",
        llm_model="deepseek-flash",
        amap_api_key="",
        web_fetch_enabled=False,
        web_search_enabled=False,
    )
    deepseek_container = build_container(deepseek_settings)
    assert deepseek_container.react_runtime._provider_adapter._policy is None
    assert resolve_provider_policy(_llm_config(base_url="https://api.openai.com/v1")) is None
    assert isinstance(resolve_provider_policy(_llm_config()), OpenCodePolicy)
