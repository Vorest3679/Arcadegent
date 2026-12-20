"""Exercise the production HTTP adapter, including the second tool-call request."""

import asyncio
import json

import httpx
import pytest

from app.agent.llm.llm_config import LLMConfig
from app.agent.llm.provider_adapter import ProviderAdapter


def adapter(protocol):
    return ProviderAdapter(LLMConfig(
        api_key="synthetic-test-key", base_url="https://fixture.invalid/v1",
        model="fixture-model", timeout_seconds=1, temperature=0.2,
        max_tokens=128, api_mode=protocol,
    ))


def install_transport(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(
        transport=httpx.MockTransport(handler), **kwargs,
    ))


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
def test_native_tool_round_trip_over_http(monkeypatch, protocol):
    requests = []
    call = {"id": "call-1", "type": "function", "function": {
        "name": "db_query_tool", "arguments": '{"city_name":"上海"}',
    }}
    response_call = {"type": "function_call", "call_id": "call-1",
                     "name": "db_query_tool", "arguments": '{"city_name":"上海"}'}

    def handle(request):
        payload = json.loads(request.content)
        requests.append(payload)
        assert request.headers["authorization"] == "Bearer synthetic-test-key"
        if protocol == "responses":
            assert request.url.path == "/v1/responses"
            body = {"id": f"r{len(requests)}", "model": "reported-model", "status": "completed",
                    "output": [response_call] if len(requests) == 1 else [],
                    "output_text": "找到了合成机厅" if len(requests) == 2 else None}
        else:
            assert request.url.path == "/v1/chat/completions"
            message = ({"role": "assistant", "content": None, "tool_calls": [call],
                        "reasoning_content": "保留工具轮次推理"} if len(requests) == 1
                       else {"role": "assistant", "content": "找到了合成机厅"})
            body = {"id": f"r{len(requests)}", "model": "reported-model", "choices": [
                {"message": message, "finish_reason": "tool_calls" if len(requests) == 1 else "stop"}]}
        return httpx.Response(200, json=body)

    install_transport(monkeypatch, handle)
    subject = adapter(protocol)

    async def run():
        history = [{"role": "user", "content": "找上海机厅"}]
        tools = [{"type": "function", "function": {"name": "db_query_tool",
                  "parameters": {"type": "object", "properties": {"city_name": {"type": "string"}}}}}]
        first = await subject.complete(instructions="test", messages=history, tools=tools)
        assert first.error is None
        assert first.tool_calls[0].arguments == {"city_name": "上海"}
        history += [{"role": "assistant", "content": "", **first.transcript},
                    {"role": "tool", "tool_call_id": first.tool_calls[0].call_id,
                     "name": "db_query_tool", "content": '{"shops":[900001]}'}]
        final = await subject.complete(instructions="test", messages=history, tools=tools)
        assert final.error is None
        assert final.text == "找到了合成机厅"
        assert final.reported_model == "reported-model"
        assert final.provider_ttft_ms is None
        assert final.stream_mode == "synthetic"
        assert final.duration_ms >= 0

    asyncio.run(run())
    assert len(requests) == 2
    if protocol == "responses":
        assert requests[1]["input"][-2:] == [response_call, {
            "type": "function_call_output", "call_id": "call-1", "output": '{"shops":[900001]}'}]
        assert "previous_response_id" not in requests[1]
    else:
        assert requests[1]["messages"][-2]["tool_calls"] == [call]
        assert requests[1]["messages"][-2]["reasoning_content"] == "保留工具轮次推理"
        assert requests[1]["messages"][-1] == {
            "role": "tool", "tool_call_id": "call-1", "content": '{"shops":[900001]}'}


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("failure", ["401", "429", "503", "html", "empty", "array", "timeout"])
def test_provider_failure_is_structured_and_never_switches_protocol(monkeypatch, protocol, failure):
    requests = []

    def handle(request):
        requests.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("fixture timeout", request=request)
        if failure.isdigit():
            return httpx.Response(int(failure), text="synthetic-test-key must not leak")
        return httpx.Response(200, text={"html": "<html>bad gateway</html>", "empty": "{}", "array": "[]"}[failure])

    install_transport(monkeypatch, handle)
    result = asyncio.run(adapter(protocol).complete(instructions="test", messages=[], tools=[]))
    assert result.status == "failed"
    assert result.text is None
    assert result.error
    assert "synthetic-test-key" not in str(result.error)
    assert len(requests) == 1
    assert result.protocol == protocol


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
def test_truncation_retains_usage_and_cannot_be_success(monkeypatch, protocol):
    if protocol == "responses":
        usage = {"input_tokens": 100, "output_tokens": 30, "total_tokens": 130,
                 "input_tokens_details": {"cached_tokens": 60},
                 "output_tokens_details": {"reasoning_tokens": 20}}
        body = {"status": "incomplete", "output_text": "partial",
                "incomplete_details": {"reason": "max_output_tokens"}, "usage": usage}
    else:
        usage = {"prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130,
                 "prompt_tokens_details": {"cached_tokens": 60},
                 "completion_tokens_details": {"reasoning_tokens": 20}}
        body = {"choices": [{"message": {"content": "partial"}, "finish_reason": "length"}], "usage": usage}
    install_transport(monkeypatch, lambda request: httpx.Response(200, json=body))
    result = asyncio.run(adapter(protocol).complete(instructions="test", messages=[], tools=[]))
    assert result.error and result.status == "incomplete"
    assert result.raw_usage == usage
    assert result.usage == {"input_tokens": 100, "output_tokens": 30, "total_tokens": 130,
                            "cached_input_tokens": 60, "reasoning_tokens": 20}


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
def test_near_token_limit_compaction_returns_short_summary_over_http(monkeypatch, protocol):
    from app.agent.context.assembler import ContextAssembler
    from app.agent.context.compaction import COMPACTION_PROMPT, ContextCompactor
    from app.agent.context.prompt_loader import PromptLoader
    from app.agent.context.renderer import CONTEXT_UPDATES_KEY, ContextRenderer, is_completed_compaction_turn
    from app.agent.llm.model_gateway import ThinkRequest
    from app.agent.runtime.session_state import AgentSessionState, AgentTurn
    from app.agent.subagents.roster import AgentDefinition
    from app.infra.db.local import InMemorySessionStateRepository

    class _Loader(PromptLoader):
        def base_prompt(self) -> str:
            return "base"

        def agent_prompt(self, subagent: AgentDefinition) -> str:
            return "agent"

    requests = []
    short_summary = "【摘要】保留暗号 token-9527，偏好上海地铁 10 分钟内。"
    long_filler = "冗余历史细节记录" * 120

    def handle(request):
        payload = json.loads(request.content)
        requests.append(payload)
        call_no = len(requests)
        if protocol == "responses":
            if call_no == 1:
                body = {"id": "r1", "model": "reported-model", "status": "completed",
                        "output": [{"type": "function_call", "call_id": "tc1", "name": "echo", "arguments": "{}"}]}
            elif call_no == 2:
                body = {"id": "r2", "model": "reported-model", "status": "completed",
                        "output": [], "output_text": short_summary,
                        "usage": {"input_tokens": 920, "output_tokens": 24, "total_tokens": 944}}
            else:
                body = {"id": "r3", "model": "reported-model", "status": "completed",
                        "output": [], "output_text": "token-9527"}
        else:
            if call_no == 1:
                msg = {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "tc1", "type": "function", "function": {"name": "echo", "arguments": "{}"}}]}
                body = {"id": "r1", "model": "reported-model", "choices": [{"message": msg, "finish_reason": "tool_calls"}]}
            elif call_no == 2:
                body = {"id": "r2", "model": "reported-model", "choices": [
                    {"message": {"role": "assistant", "content": short_summary}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 920, "completion_tokens": 24, "total_tokens": 944}}
            else:
                body = {"id": "r3", "model": "reported-model", "choices": [
                    {"message": {"role": "assistant", "content": "token-9527"}, "finish_reason": "stop"}]}
        return httpx.Response(200, json=body)

    install_transport(monkeypatch, handle)
    subject = adapter(protocol)
    profile = AgentDefinition(name="main_agent", prompt="main.md", role="entry", allowed_tools=[])
    assembler = ContextAssembler(prompt_loader=_Loader())
    renderer = ContextRenderer()
    compactor = ContextCompactor(
        provider_adapter=subject,
        context_renderer=renderer,
        session_store=InMemorySessionStateRepository(),
        context_window_tokens=1000,
        threshold_ratio=0.85,
    )
    state = AgentSessionState(
        session_id="s_contract_cmp",
        active_subagent="main_agent",
        working_memory={"_context_snapshots": {"conversation": {"city": '"上海"'}}},
        turns=[
            AgentTurn(
                role="user",
                content=f"暗号 token-9527。{long_filler}",
                payload={CONTEXT_UPDATES_KEY: ['runtime_state.city has updated:"上海"']},
            ),
            AgentTurn(
                role="assistant",
                content="",
                payload={"model": {"usage": {"input_tokens": 860, "output_tokens": 30}}},
            ),
            AgentTurn(role="assistant", content=f"已收到。{long_filler}", payload={"final": True}),
        ],
    )
    history_chars = sum(len(t.content) for t in state.turns)
    tools = [{"type": "function", "function": {"name": "echo", "parameters": {"type": "object"}}}]

    async def run():
        pre_ctx = assembler.build(session_state=state, request=None, subagent=profile)
        req = ThinkRequest(instructions=pre_ctx.instructions, messages=pre_ctx.messages, tools=tools)
        trigger = await compactor.check_threshold(state=state, request=req)
        assert trigger is not None and trigger.tokens_before == 890 and trigger.context_limit == 1000
        assert await compactor.compact(state=state, request=req, trigger=trigger) is True

        state.turns.append(AgentTurn(role="user", content="暗号是什么？"))
        post_ctx = assembler.build(session_state=state, request=None, subagent=profile)
        return await subject.complete(instructions=post_ctx.instructions, messages=post_ctx.messages, tools=[])

    followup = asyncio.run(run())
    anchor = next(t for t in reversed(state.turns) if is_completed_compaction_turn(t))
    assert anchor.role == "assistant"
    assert 0 < len(anchor.content) < history_chars
    assert "token-9527" in anchor.content
    assert followup.error is None and followup.text == "token-9527"
    # Call 1 tried a tool call -> Call 2 retried without tools -> Call 3 ran on compacted Layer-2/3 reset.
    assert len(requests) == 3
    key = "input" if protocol == "responses" else "messages"
    assert requests[0][key][-1]["content"] == COMPACTION_PROMPT
    assert "tools" not in requests[1]
    assert [m["role"] for m in requests[2][key][-3:]] == ["user", "assistant", "user"]
    assert short_summary in requests[2][key][-2]["content"]
    assert long_filler not in json.dumps(requests[2], ensure_ascii=False)
