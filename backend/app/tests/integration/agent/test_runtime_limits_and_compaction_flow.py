"""Integration tests for unlimited steps, 5x duplicate tool guard, step timeout and 85% compaction."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path
from typing import Any

from app.agent.context.assembler import ContextAssembler
from app.agent.context.compaction import (
    COMPACTION_CONTINUE_PROMPT,
    COMPACTION_PROMPT,
    ERROR_COMPACTION_FAILED,
)
from app.agent.context.prompt_loader import DirectoryPromptLoader
from app.agent.context.renderer import is_compaction_turn
from app.agent.llm.provider_adapter import ModelResponse, ModelToolCall
from app.agent.runtime.domain_port import BaseTurnDomain
from app.agent.runtime.events import KernelEvent
from app.agent.runtime.kernel import AgentKernel, TurnInput
from app.agent.runtime.session_state import AgentSessionState
from app.agent.subagents.agent_node import AgentNode
from app.agent.subagents.roster import AgentDefinition
from app.agent.tools.base import ProviderExecutionResult, ToolDescriptor
from app.agent.tools.local import LocalToolProvider
from app.agent.tools.permission import ToolPermissionChecker
from app.agent.tools.registry import ToolRegistry
from app.domain.arcade.display import ArcadeDisplay
from app.protocol.messages import ChatRequest
from app.services.arcade.arcade_geo_resolver import ArcadeGeoResolver, ArcadeGeoResolverConfig
from app.services.arcade.arcade_payload_mapper import ArcadePayloadMapper
from app.services.chat.chat_session_detail import ChatSessionDetailService
from app.services.chat.chat_session_summary import summarize_state, visible_turns
from app.session.injector import CollectingPublisher


class _MemStore:
    def __init__(self) -> None:
        self.states: dict[str, AgentSessionState] = {}

    def get_or_create_session(self, session_id: str) -> AgentSessionState:
        return deepcopy(self.states.get(session_id) or AgentSessionState(session_id=session_id))

    def save_session(self, state: AgentSessionState) -> None:
        self.states[state.session_id] = deepcopy(state)


class _Roster:
    entry_name = "main_agent"

    def __init__(self, allowed_tools: tuple[str, ...] = ("echo", "slow")) -> None:
        self._allowed = list(allowed_tools)

    def get(self, name: str) -> AgentDefinition:
        return AgentDefinition(name=name, prompt="main_agent.md", role="entry", allowed_tools=self._allowed)

    def node(self, name: str) -> AgentNode:
        return AgentNode(profile=self.get(name), scope="conversation", publish_text=True, spawnable=())


class _RecordingTools:
    def __init__(self, *, slow_delay: float = 0.0) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.slow_delay = slow_delay

    async def get_tools(self) -> dict[str, ToolDescriptor]:
        return {
            "echo": ToolDescriptor(name="echo", description="echo", input_schema={"type": "object"}),
            "slow": ToolDescriptor(name="slow", description="slow", input_schema={"type": "object"}),
        }

    async def execute(self, *, tool_name: str, raw_arguments: dict[str, Any], validated_arguments: Any = None):
        self.calls.append((tool_name, dict(raw_arguments)))
        if tool_name == "slow" and self.slow_delay > 0:
            await asyncio.sleep(self.slow_delay)
        return ProviderExecutionResult(status="completed", output={"ok": True, "args": dict(raw_arguments)})

    async def refresh(self) -> None:
        return None

    def health(self) -> dict[str, Any]:
        return {}


class _CapturingProvider:
    streaming = False

    def __init__(
        self,
        responses: list[ModelResponse],
        *,
        delay_seconds: float = 0.0,
        context_window_tokens: int | None = None,
    ) -> None:
        self._responses = list(responses)
        self._delay_seconds = delay_seconds
        self.context_window_tokens = context_window_tokens
        self.requests: list[dict[str, Any]] = []

    async def complete(self, **kwargs: Any) -> ModelResponse:
        self.requests.append(
            {
                "instructions": kwargs["instructions"],
                "messages": deepcopy(kwargs["messages"]),
                "tools": deepcopy(kwargs["tools"]),
                "hints": deepcopy(kwargs.get("runtime_hints") or {}),
            }
        )
        if self._delay_seconds > 0:
            await asyncio.sleep(self._delay_seconds)
        return self._responses.pop(0)


class _StateDomain(BaseTurnDomain):
    def __init__(self, snapshot: dict[str, Any] | None = None) -> None:
        self._snapshot = dict(snapshot or {})

    def context_snapshot(self, *, state, request, subagent, trigger):
        return dict(self._snapshot)


class _EmptyDisplay:
    def session_display(self, state: AgentSessionState) -> ArcadeDisplay:
        return ArcadeDisplay()


def _call_resp(
    call_id: str,
    name: str,
    arguments: dict[str, Any],
    *,
    usage: dict[str, Any] | None = None,
) -> ModelResponse:
    return ModelResponse(
        text=None,
        status="completed",
        protocol="chat_completions",
        reported_model="stub",
        usage=usage or {},
        tool_calls=[ModelToolCall(call_id=call_id, name=name, arguments=arguments)],
        transcript={
            "chat_message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": name, "arguments": "{}"},
                    }
                ],
            }
        },
    )


def _text_resp(text: str, *, usage: dict[str, Any] | None = None) -> ModelResponse:
    return ModelResponse(
        text=text,
        status="completed",
        protocol="chat_completions",
        reported_model="stub",
        usage=usage or {},
        transcript={"chat_message": {"role": "assistant", "content": text}},
    )


def _build_kernel(
    tmp_path: Path,
    *,
    provider: _CapturingProvider,
    store: _MemStore,
    tools: _RecordingTools | None = None,
    domain: BaseTurnDomain | None = None,
    worker_max_steps: int = 64,
    step_timeout_seconds: float | None = 180.0,
    max_consecutive_same_tool_calls: int | None = 5,
    context_window_tokens: int | None = None,
    compaction_threshold: float = 0.85,
) -> AgentKernel:
    (tmp_path / "system_base.md").write_text("System base.", encoding="utf-8")
    (tmp_path / "main_agent.md").write_text("Main instructions.", encoding="utf-8")
    registry = ToolRegistry(
        providers={"test": tools or _RecordingTools()},
        permission_checker=ToolPermissionChecker(),
        local_provider=LocalToolProvider(),
    )
    return AgentKernel(
        context_builder=ContextAssembler(prompt_loader=DirectoryPromptLoader([tmp_path])),
        subagent_builder=_Roster(),  # type: ignore[arg-type]
        tool_registry=registry,
        provider_adapter=provider,  # type: ignore[arg-type]
        session_store=store,  # type: ignore[arg-type]
        worker_max_steps=worker_max_steps,
        step_timeout_seconds=step_timeout_seconds,
        max_consecutive_same_tool_calls=max_consecutive_same_tool_calls,
        context_window_tokens=context_window_tokens,
        compaction_threshold=compaction_threshold,
        domain=domain,
    )


def _run_turn(kernel: AgentKernel, message: str, *, session_id: str = "s_test"):
    events = CollectingPublisher()
    req = ChatRequest(session_id=session_id, message=message)
    turn = TurnInput(
        session_id=session_id,
        client_id=None,
        message=message,
        request=req,
        request_payload=req.model_dump(mode="json"),
    )
    result = asyncio.run(kernel.run_turn(turn, events=events))
    return result, events


def test_unbounded_steps_allows_more_than_20_steps(tmp_path: Path) -> None:
    store = _MemStore()
    tools = _RecordingTools()
    responses = [_call_resp(f"c_{i}", "echo", {"step": i}) for i in range(25)]
    responses.append(_text_resp("all 25 steps finished"))
    provider = _CapturingProvider(responses)
    kernel = _build_kernel(tmp_path, provider=provider, store=store, tools=tools)

    result, _ = _run_turn(kernel, "run 25 steps")

    assert result.status == "completed"
    assert result.text == "all 25 steps finished"
    assert len(tools.calls) == 25


def test_consecutive_identical_tool_calls_trips_on_fifth_and_preserves_pairing(tmp_path: Path) -> None:
    store = _MemStore()
    tools = _RecordingTools()
    responses = [_call_resp(f"c_{i}", "echo", {"q": "same"}) for i in range(5)]
    provider = _CapturingProvider(responses)
    kernel = _build_kernel(
        tmp_path,
        provider=provider,
        store=store,
        tools=tools,
        max_consecutive_same_tool_calls=5,
    )

    result, events = _run_turn(kernel, "loop forever")

    assert result.status == "failed"
    assert result.model_error is not None
    assert result.model_error["type"] == "repeated_tool_call"
    # 5th identical call was intercepted before execution!
    assert len(tools.calls) == 4
    # Every assistant tool_call has a matching role="tool" turn for API validity.
    saved = store.states["s_test"]
    tool_turn_ids = [t.call_id for t in saved.turns if t.role == "tool"]
    assert tool_turn_ids == ["c_0", "c_1", "c_2", "c_3", "c_4"]
    assert any(name == KernelEvent.TOOL_FAILED and data.get("call_id") == "c_4" for name, data, _ in events.events)


def test_four_identical_tool_calls_then_different_args_resets_guard(tmp_path: Path) -> None:
    store = _MemStore()
    tools = _RecordingTools()
    responses = [
        *[_call_resp(f"c_{i}", "echo", {"q": "same"}) for i in range(4)],
        _call_resp("c_diff", "echo", {"q": "different"}),
        _text_resp("recovered"),
    ]
    provider = _CapturingProvider(responses)
    kernel = _build_kernel(tmp_path, provider=provider, store=store, tools=tools)

    result, _ = _run_turn(kernel, "almost loop")

    assert result.status == "completed"
    assert result.text == "recovered"
    assert len(tools.calls) == 5


def test_per_step_timeout_interrupts_hanging_tool_and_keeps_protocol_valid(tmp_path: Path) -> None:
    store = _MemStore()
    tools = _RecordingTools(slow_delay=0.5)
    provider = _CapturingProvider([_call_resp("c_slow", "slow", {"x": 1})])
    kernel = _build_kernel(
        tmp_path,
        provider=provider,
        store=store,
        tools=tools,
        step_timeout_seconds=0.1,
    )

    result, _ = _run_turn(kernel, "hang tool")

    assert result.status == "failed"
    assert result.model_error is not None
    assert result.model_error["type"] == "step_timeout"
    saved = store.states["s_test"]
    tool_turns = [t for t in saved.turns if t.role == "tool"]
    assert len(tool_turns) == 1
    assert tool_turns[0].call_id == "c_slow"
    assert tool_turns[0].payload["status"] == "failed"


def test_per_step_timeout_does_not_cap_total_turn_duration_across_fast_steps(tmp_path: Path) -> None:
    store = _MemStore()
    tools = _RecordingTools(slow_delay=0.06)
    # 4 steps * 0.06s = 0.24s total > 0.18s per-step timeout, yet each step is < 0.18s.
    responses = [
        *[_call_resp(f"c_{i}", "slow", {"i": i}) for i in range(4)],
        _text_resp("multi-step ok"),
    ]
    provider = _CapturingProvider(responses)
    kernel = _build_kernel(
        tmp_path,
        provider=provider,
        store=store,
        tools=tools,
        step_timeout_seconds=0.18,
    )

    result, _ = _run_turn(kernel, "several fast steps")

    assert result.status == "completed"
    assert result.text == "multi-step ok"


def test_mid_turn_compaction_at_85_percent_anchors_context_and_hides_summary_from_client(tmp_path: Path) -> None:
    store = _MemStore()
    tools = _RecordingTools()
    domain = _StateDomain({"locale": "zh-CN", "region": "shanghai"})
    secret_summary = "COMPRESSED_MEMORY_FACT_98765"
    # context_window_tokens=1000 -> 85% threshold = 850 tokens.
    responses = [
        # Step 1: model calls echo; provider reports 860 input tokens (>= 850!).
        _call_resp("c_1", "echo", {"k": 1}, usage={"input_tokens": 860, "output_tokens": 20}),
        # Silent compaction call triggered before step 2.
        _text_resp(secret_summary, usage={"input_tokens": 900, "output_tokens": 40}),
        # Step 2: model answers using the compacted context.
        _text_resp("最终回复给用户", usage={"input_tokens": 120, "output_tokens": 20}),
    ]
    provider = _CapturingProvider(responses, context_window_tokens=1000)
    kernel = _build_kernel(
        tmp_path,
        provider=provider,
        store=store,
        tools=tools,
        domain=domain,
        context_window_tokens=1000,
        compaction_threshold=0.85,
    )

    result, events = _run_turn(kernel, "帮我查一个很长的问题")

    assert result.status == "completed"
    assert result.text == "最终回复给用户"
    assert len(provider.requests) == 3

    # Request 2 is the silent compaction call with the fixed prompt appended.
    compaction_req = provider.requests[1]
    assert compaction_req["hints"].get("compaction") is True
    assert compaction_req["messages"][-1] == {"role": "user", "content": COMPACTION_PROMPT}

    # Request 3 starts from Layer-3 state preface + Layer-2 assistant summary + continue prompt.
    post_req = provider.requests[2]
    assert [m["role"] for m in post_req["messages"]] == ["user", "assistant", "user"]
    assert "runtime_state.locale has updated:" in post_req["messages"][0]["content"]
    assert "[compacted_conversation_history]" in post_req["messages"][1]["content"]
    assert secret_summary in post_req["messages"][1]["content"]
    assert post_req["messages"][2]["content"] == COMPACTION_CONTINUE_PROMPT
    assert all("帮我查一个很长的问题" not in m["content"] for m in post_req["messages"])

    # SSE events expose ONLY the compaction call lifecycle, never prompt or summary text.
    compaction_events = [
        name
        for name, _, _ in events.events
        if name in {KernelEvent.CONTEXT_COMPACTION_STARTED, KernelEvent.CONTEXT_COMPACTION_COMPLETED}
    ]
    assert compaction_events == [
        KernelEvent.CONTEXT_COMPACTION_STARTED,
        KernelEvent.CONTEXT_COMPACTION_COMPLETED,
    ]
    for _, data, _ in events.events:
        serialized = str(data)
        assert secret_summary not in serialized
        assert "系统记忆压缩指令" not in serialized

    # Persisted session keeps all turns, while visible_turns and ChatSessionDetailService hide summary text.
    saved = store.states["s_test"]
    assert any(is_compaction_turn(t) for t in saved.turns)
    vis = visible_turns(saved.turns)
    assert [(t.role, t.content) for t in vis] == [
        ("user", "帮我查一个很长的问题"),
        ("assistant", "最终回复给用户"),
    ]
    summary = summarize_state(saved)
    assert summary.title == "帮我查一个很长的问题"
    assert summary.visible_turn_count == 2

    detail_service = ChatSessionDetailService(
        display_source=_EmptyDisplay(),
        payload_mapper=ArcadePayloadMapper(
            geo_resolver=ArcadeGeoResolver(
                config=ArcadeGeoResolverConfig(
                    api_key="",
                    base_url="https://fixture.invalid",
                    cache_path=tmp_path / "geo.json",
                    sync_limit=0,
                )
            )
        ),
    )
    detail = detail_service.project(saved, status="completed", current_run=None)
    assert len(detail.turns) == 2
    step_kinds = [step.kind for step in detail.turns[0].steps]
    assert step_kinds == ["tool", "compaction"]
    assert secret_summary not in detail.model_dump_json()
    assert "系统记忆压缩指令" not in detail.model_dump_json()


def test_post_turn_compaction_anchors_next_user_turn_with_ack_boundary(tmp_path: Path) -> None:
    store = _MemStore()
    tools = _RecordingTools()
    responses = [
        # Turn 1: reply crosses 85% (900 / 1000).
        _text_resp("第一轮回复", usage={"input_tokens": 820, "output_tokens": 80}),
        # Post-turn compaction runs silently before turn 1 finishes.
        _text_resp("第一轮摘要记忆", usage={"input_tokens": 920, "output_tokens": 30}),
        # Turn 2: answers from compacted baseline.
        _text_resp("第二轮回复", usage={"input_tokens": 140, "output_tokens": 20}),
    ]
    provider = _CapturingProvider(responses, context_window_tokens=1000)
    kernel = _build_kernel(
        tmp_path,
        provider=provider,
        store=store,
        tools=tools,
        context_window_tokens=1000,
        compaction_threshold=0.85,
    )

    res1, events1 = _run_turn(kernel, "第一轮问题")
    assert res1.status == "completed"
    assert any(name == KernelEvent.CONTEXT_COMPACTION_COMPLETED for name, _, _ in events1.events)

    # Check detail attaches post-turn compaction to the assistant turn so reload matches live order.
    detail_service = ChatSessionDetailService(
        display_source=_EmptyDisplay(),
        payload_mapper=ArcadePayloadMapper(
            geo_resolver=ArcadeGeoResolver(
                config=ArcadeGeoResolverConfig(
                    api_key="",
                    base_url="https://fixture.invalid",
                    cache_path=tmp_path / "geo.json",
                    sync_limit=0,
                )
            )
        ),
    )
    detail1 = detail_service.project(store.states["s_test"], status="completed", current_run=None)
    assert [s.kind for s in detail1.turns[0].steps] == []
    assert [s.kind for s in detail1.turns[1].steps] == ["compaction"]

    res2, _ = _run_turn(kernel, "第二轮追问")
    assert res2.status == "completed"
    assert res2.text == "第二轮回复"

    # Turn 2's model request starts from [user(state), assistant(summary), user(turn2)].
    turn2_messages = provider.requests[2]["messages"]
    assert [m["role"] for m in turn2_messages] == ["user", "assistant", "user"]
    assert "[context_compaction]" in turn2_messages[0]["content"]
    assert "第一轮摘要记忆" in turn2_messages[1]["content"]
    assert turn2_messages[2]["content"] == "第二轮追问"


def test_dynamic_provider_context_window_1m_avoids_premature_compaction_and_triggers_at_85_percent(
    tmp_path: Path,
) -> None:
    store = _MemStore()
    tools = _RecordingTools()

    class _DynamicWindowProvider(_CapturingProvider):
        async def resolve_context_window_tokens(self, *, model: str | None = None) -> int | None:
            return 1_000_000

    responses = [
        # Step 1: 150K tokens — well below 85% of 1M (850K), must NOT trigger compaction.
        _call_resp("c_1", "echo", {"k": 1}, usage={"input_tokens": 150_000, "output_tokens": 200}),
        # Step 2: 860K tokens — crosses 85% of 1M, triggers compaction before step 3.
        _call_resp("c_2", "echo", {"k": 2}, usage={"input_tokens": 860_000, "output_tokens": 200}),
        # Silent compaction response.
        _text_resp("1M 上下文压缩摘要", usage={"input_tokens": 870_000, "output_tokens": 500}),
        # Step 3: final answer from compacted baseline.
        _text_resp("1M 窗口任务完成", usage={"input_tokens": 2000, "output_tokens": 50}),
    ]
    provider = _DynamicWindowProvider(responses)
    kernel = _build_kernel(
        tmp_path,
        provider=provider,
        store=store,
        tools=tools,
        # Unset static limit: must dynamically resolve 1_000_000 from provider.
        context_window_tokens=None,
        compaction_threshold=0.85,
    )

    result, events = _run_turn(kernel, "大上下文任务")

    assert result.status == "completed"
    assert result.text == "1M 窗口任务完成"
    assert len(provider.requests) == 4
    # Request 2 (after 150K tokens) was NOT a compaction call.
    assert provider.requests[1]["hints"].get("compaction") is not True
    # Request 3 (after 860K tokens) WAS the silent compaction call.
    assert provider.requests[2]["hints"].get("compaction") is True
    # Request 4 starts cleanly from the compacted memory reset (Layer-3 state + Layer-2 assistant summary + continue).
    assert [m["role"] for m in provider.requests[3]["messages"]] == ["user", "assistant", "user"]
    assert "1M 上下文压缩摘要" in provider.requests[3]["messages"][1]["content"]
    compaction_events = [
        data
        for name, data, _ in events.events
        if name == KernelEvent.CONTEXT_COMPACTION_COMPLETED
    ]
    assert len(compaction_events) == 1
    assert compaction_events[0]["context_limit"] == 1_000_000


def test_compaction_failure_sanitizes_exception_details_from_sse_and_persisted_turn(tmp_path: Path) -> None:
    store = _MemStore()
    tools = _RecordingTools()
    sensitive_secret = "https://internal-upstream.invalid/v1/chat?api_key=sk-secret-leak"

    class _ExplodingCompactionProvider(_CapturingProvider):
        async def complete(self, **kwargs: Any) -> ModelResponse:
            if (kwargs.get("runtime_hints") or {}).get("compaction"):
                raise RuntimeError(f"upstream failed at {sensitive_secret}")
            return await super().complete(**kwargs)

    provider = _ExplodingCompactionProvider(
        [
            _call_resp("c_1", "echo", {"k": 1}, usage={"input_tokens": 900, "output_tokens": 20}),
            _text_resp("继续完成回答", usage={"input_tokens": 950, "output_tokens": 20}),
        ],
        context_window_tokens=1000,
    )
    kernel = _build_kernel(
        tmp_path,
        provider=provider,
        store=store,
        tools=tools,
        context_window_tokens=1000,
        compaction_threshold=0.85,
    )

    result, events = _run_turn(kernel, "触发压缩异常")

    assert result.status == "completed"
    failed_events = [
        data
        for name, data, _ in events.events
        if name == KernelEvent.CONTEXT_COMPACTION_FAILED
    ]
    assert failed_events
    for data in failed_events:
        assert data["error"] == ERROR_COMPACTION_FAILED
        assert sensitive_secret not in str(data)
    saved = store.states["s_test"]
    compaction_turns = [t for t in saved.turns if is_compaction_turn(t)]
    assert compaction_turns
    for turn in compaction_turns:
        assert turn.payload["compaction"]["error"] == ERROR_COMPACTION_FAILED
        assert sensitive_secret not in str(turn.payload)


def test_standalone_probe_context_compaction_script_verifies_short_summary(monkeypatch) -> None:
    import json
    import re
    import httpx
    from app.agent.llm.llm_config import LLMConfig
    from app.agent.llm.provider_adapter import ProviderAdapter
    from scripts.probe_context_compaction import run_probe

    mode = {"bloated": False}
    original = httpx.AsyncClient

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={"object": "list", "data": [{"id": "deepseek-flash", "context_window": 1_000_000}]},
            )
        payload = json.loads(request.content)
        all_text = "\n".join(str(m.get("content") or "") for m in payload["messages"])
        match = re.search(r"arcade-cmp-[0-9a-f]{8}", all_text)
        assert match is not None
        marker = match.group(0)
        if mode["bloated"]:
            reply = f"{marker} " + ("超长复读内容" * 800)
        elif "系统记忆压缩指令" in str(payload["messages"][-1].get("content") or ""):
            reply = f"【摘要】关键暗号：{marker}；上海地铁 10 分钟内，排除周日休息。"
        else:
            reply = marker
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 920, "completion_tokens": 25, "total_tokens": 945},
            },
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs),
    )
    adapter = ProviderAdapter(
        LLMConfig(
            api_key="test-key",
            base_url="https://fixture.invalid",
            model="deepseek-flash",
            timeout_seconds=10.0,
            temperature=0.2,
            max_tokens=1024,
        )
    )

    passed = asyncio.run(run_probe(adapter, model_name="deepseek-flash"))
    assert passed.status == "passed"
    assert passed.discovered_context_window == 1_000_000
    assert 0 < passed.summary_chars < passed.history_chars
    assert passed.compression_ratio is not None and passed.compression_ratio < 0.2
    assert passed.retained_marker is True
    assert passed.followup_recalled_marker is True

    mode["bloated"] = True
    failed = asyncio.run(run_probe(adapter, model_name="deepseek-flash"))
    assert failed.status == "failed"
    assert failed.error == "compaction_summary_not_short"
