"""Unit tests for unbounded step budgets, duplicate tool guards and renderer compaction anchors."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.agent.context.assembler import ContextAssembler
from app.agent.context.compaction import COMPACTION_CONTINUE_PROMPT, latest_reported_tokens
from app.agent.context.prompt_loader import DirectoryPromptLoader
from app.agent.context.renderer import (
    COMPACTION_PAYLOAD_KEY,
    CONTEXT_UPDATES_KEY,
    ContextRenderer,
    is_compaction_turn,
    is_completed_compaction_turn,
    latest_compaction_index,
)
from app.agent.llm.llm_config import build_llm_config
from app.agent.runtime.budget import ConsecutiveToolCallGuard, DEFAULT_WORKER_MAX_STEPS, RunBudget
from app.agent.runtime.session_state import AgentSessionState, AgentTurn
from app.agent.subagents.roster import AgentDefinition


def _make_prompts(tmp_path: Path) -> Path:
    (tmp_path / "system_base.md").write_text("Base prompt.", encoding="utf-8")
    (tmp_path / "main_agent.md").write_text("Main prompt.", encoding="utf-8")
    return tmp_path


def _entry_profile() -> AgentDefinition:
    return AgentDefinition(name="main_agent", prompt="main_agent.md", role="entry", allowed_tools=[])


def test_unbounded_main_budget_and_default_64_step_worker_child_budget() -> None:
    budget = RunBudget()
    assert not budget.bounded
    assert not budget.exhausted
    for expected in range(1, 75):
        assert budget.next() == expected
    child = budget.child()
    assert child.bounded
    assert child.worker_max_steps == DEFAULT_WORKER_MAX_STEPS == 64
    for expected in range(1, 65):
        assert child.next() == expected
    assert child.exhausted


def test_consecutive_tool_call_guard_trips_on_fifth_identical_call_and_resets_on_change() -> None:
    guard = ConsecutiveToolCallGuard(limit=5)
    for _ in range(4):
        assert guard.check_and_record("search", '{"q":"a"}') is False
    # Different args reset the streak.
    assert guard.check_and_record("search", '{"q":"b"}') is False
    for _ in range(3):
        assert guard.check_and_record("search", '{"q":"b"}') is False
    assert guard.check_and_record("search", '{"q":"b"}') is True

    # Different tool resets the streak.
    assert guard.check_and_record("other", '{"q":"b"}') is False
    assert guard.streak == 1


def test_build_llm_config_resolves_context_window_tokens() -> None:
    cfg = build_llm_config(
        {"context_window_tokens": 131072},
        api_key="k",
        profile_name="default",
        base_url="https://api.example.com",
        model="m",
        timeout_seconds=20,
        temperature=0.2,
        max_tokens=4096,
    )
    assert cfg.context_window_tokens == 131072

    overridden = build_llm_config(
        {"context_window_tokens": 131072},
        api_key="k",
        profile_name="default",
        base_url="https://api.example.com",
        model="m",
        timeout_seconds=20,
        temperature=0.2,
        max_tokens=4096,
        context_window_tokens=65536,
        explicit={"context_window_tokens"},
    )
    assert overridden.context_window_tokens == 65536


def test_renderer_capture_compaction_resets_cursor_and_anchors_context_assembler(tmp_path: Path) -> None:
    prompts = _make_prompts(tmp_path)
    assembler = ContextAssembler(prompt_loader=DirectoryPromptLoader([prompts]))
    profile = _entry_profile()
    live_state: dict[str, Any] = {"locale": "zh-CN", "filters": {"city": "sh"}}
    renderer = ContextRenderer(snapshot_fn=lambda **_: dict(live_state))
    state = AgentSessionState(session_id="s_cmp")

    u1_updates = renderer.capture_updates(
        state=state,
        request=None,
        subagent=profile,
        scope="conversation",
        trigger="user_turn",
    )
    state.turns.append(AgentTurn(role="user", content="old question 1", payload={CONTEXT_UPDATES_KEY: u1_updates}))
    state.turns.append(AgentTurn(role="assistant", content="old answer 1", payload={"final": True}))

    # Without compaction or explicit turn limit, full history is preserved.
    pre_ctx = assembler.build(session_state=state, request=None, subagent=profile)
    assert [m["role"] for m in pre_ctx.messages] == ["user", "assistant"]
    assert "old question 1" in pre_ctx.messages[0]["content"]

    # Capture a completed compaction turn via ContextRenderer (reusing existing cursor).
    compaction_turn = renderer.capture_compaction(
        state=state,
        scope="conversation",
        summary="核心历史：用户正在查上海相关内容。",
        compaction_id="cmp_1",
        tokens_before=112000,
        context_limit=131072,
        threshold_ratio=0.85,
    )
    assert compaction_turn.role == "assistant"
    assert is_compaction_turn(compaction_turn)
    assert is_completed_compaction_turn(compaction_turn)
    assert compaction_turn.payload[COMPACTION_PAYLOAD_KEY]["id"] == "cmp_1"
    # Baseline runtime_state is carried directly from ContextRenderer's existing snapshot cursor.
    assert any("runtime_state.locale has updated:" in line for line in compaction_turn.payload[CONTEXT_UPDATES_KEY])
    assert any("runtime_state.filters has updated:" in line for line in compaction_turn.payload[CONTEXT_UPDATES_KEY])
    state.turns.append(compaction_turn)

    # A failed compaction attempt later must NOT overwrite the anchor or cursor.
    failed_turn = renderer.capture_compaction(
        state=state,
        scope="conversation",
        summary="",
        compaction_id="cmp_fail",
        status="failed",
        error="timeout",
    )
    state.turns.append(failed_turn)
    assert latest_compaction_index(state.turns) == 2

    # Next user turn arrives with only one changed key; unchanged keys must not repeat.
    live_state["filters"] = {"city": "bj"}
    u2_updates = renderer.capture_updates(
        state=state,
        request=None,
        subagent=profile,
        scope="conversation",
        trigger="user_turn",
    )
    assert u2_updates == ['runtime_state.filters has updated:{"city":"bj"}']
    state.turns.append(AgentTurn(role="user", content="new question 2", payload={CONTEXT_UPDATES_KEY: u2_updates}))

    post_ctx = assembler.build(session_state=state, request=None, subagent=profile)
    # Pre-compaction turns are excluded; Layer-3 state user preface + Layer-2 assistant summary + new user turn.
    assert [m["role"] for m in post_ctx.messages] == ["user", "assistant", "user"]
    assert "runtime_state.locale has updated:" in post_ctx.messages[0]["content"]
    assert "[compacted_conversation_history]" in post_ctx.messages[1]["content"]
    assert "核心历史：用户正在查上海相关内容。" in post_ctx.messages[1]["content"]
    assert "new question 2" in post_ctx.messages[2]["content"]
    assert all("old question 1" not in m["content"] for m in post_ctx.messages)

    # Prefix stays byte-identical on later turns for KV-cache stability.
    state.turns.append(AgentTurn(role="assistant", content="new answer 2", payload={"final": True}))
    state.turns.append(AgentTurn(role="user", content="new question 3"))
    later_ctx = assembler.build(session_state=state, request=None, subagent=profile)
    assert later_ctx.messages[:3] == post_ctx.messages

    # Mid-turn compaction (no following user turn yet) appends the continuation user prompt.
    mid_state = AgentSessionState(session_id="s_mid")
    mid_state.turns.append(compaction_turn)
    mid_ctx = assembler.build(session_state=mid_state, request=None, subagent=profile)
    assert [m["role"] for m in mid_ctx.messages] == ["user", "assistant", "user"]
    assert mid_ctx.messages[2]["content"] == COMPACTION_CONTINUE_PROMPT


def test_latest_reported_tokens_reads_completion_usage_and_resets_after_compaction() -> None:
    state = AgentSessionState(session_id="s_est")
    state.turns.append(AgentTurn(role="user", content="hi"))
    state.turns.append(
        AgentTurn(
            role="assistant",
            content="reply",
            payload={"model": {"usage": {"input_tokens": 5000, "output_tokens": 500}}},
        )
    )
    assert latest_reported_tokens(state, "conversation") == 5500

    # After compaction, pre-compaction provider usage is ignored until a new completion runs.
    renderer = ContextRenderer()
    state.turns.append(
        renderer.capture_compaction(
            state=state,
            scope="conversation",
            summary="short summary",
            compaction_id="cmp_reset",
        )
    )
    assert latest_reported_tokens(state, "conversation") == 0


def test_provider_adapter_dynamically_loads_context_window_from_list_models(monkeypatch) -> None:
    import asyncio
    import httpx
    from app.agent.llm.llm_config import LLMConfig
    from app.agent.llm.provider_adapter import ProviderAdapter

    calls: list[str] = []

    class _FakeResponse:
        def __init__(self, status_code: int, text: str) -> None:
            self.status_code = status_code
            self.text = text

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=httpx.Request("GET", "https://api.deepseek.com/models"), response=httpx.Response(self.status_code))

    class _FakeAsyncClient:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url: str, headers: dict[str, str] | None = None):
            calls.append(url)
            return _FakeResponse(
                200,
                '{"object":"list","data":['
                '{"id":"deepseek-flash","object":"model","owned_by":"deepseek","context_window":1000000,"max_output_tokens":393216},'
                '{"id":"custom-router-model","object":"model","context_length":262144},'
                '{"id":"vllm-model","object":"model","max_model_len":524288}'
                ']}',
            )

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    adapter = ProviderAdapter(
        LLMConfig(
            api_key="test-key",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            timeout_seconds=20.0,
            temperature=0.2,
            max_tokens=32768,
        )
    )
    assert adapter.context_window_tokens is None

    resolved = asyncio.run(adapter.resolve_context_window_tokens())
    assert resolved == 1_000_000
    assert adapter.context_window_tokens == 1_000_000
    assert calls == ["https://api.deepseek.com/models"]

    # Subsequent calls hit the in-memory cache without another HTTP request.
    assert asyncio.run(adapter.resolve_context_window_tokens(model="custom-router-model")) == 262144
    assert asyncio.run(adapter.resolve_context_window_tokens(model="vllm-model")) == 524288
    assert calls == ["https://api.deepseek.com/models"]

    # Explicit config override skips GET /models entirely.
    explicit_adapter = ProviderAdapter(
        LLMConfig(
            api_key="test-key",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            timeout_seconds=20.0,
            temperature=0.2,
            max_tokens=32768,
            context_window_tokens=200000,
        )
    )
    assert asyncio.run(explicit_adapter.resolve_context_window_tokens()) == 200000
    assert calls == ["https://api.deepseek.com/models"]


def test_provider_adapter_list_models_failure_warns_once_and_falls_back_with_backoff(monkeypatch, caplog) -> None:
    import asyncio
    import logging
    import httpx
    from app.agent.llm.llm_config import LLMConfig
    from app.agent.llm.provider_adapter import DEFAULT_FALLBACK_CONTEXT_WINDOW_TOKENS, ProviderAdapter

    attempts = 0

    class _FailingClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url: str, headers: dict[str, str] | None = None):
            nonlocal attempts
            attempts += 1
            raise httpx.ConnectError("network down")

    monkeypatch.setattr(httpx, "AsyncClient", _FailingClient)
    adapter = ProviderAdapter(
        LLMConfig(
            api_key="test-key",
            base_url="https://api.deepseek.com",
            model="deepseek-flash",
            timeout_seconds=20.0,
            temperature=0.2,
            max_tokens=32768,
        )
    )

    with caplog.at_level(logging.WARNING):
        assert asyncio.run(adapter.resolve_context_window_tokens()) == DEFAULT_FALLBACK_CONTEXT_WINDOW_TOKENS
        assert asyncio.run(adapter.resolve_context_window_tokens()) == DEFAULT_FALLBACK_CONTEXT_WINDOW_TOKENS
    assert attempts == 1
    fallback_warnings = [rec for rec in caplog.records if "llm.context_window_fallback" in rec.getMessage()]
    assert len(fallback_warnings) == 1
