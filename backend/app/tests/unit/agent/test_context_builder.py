"""Unit tests for generic ContextAssembler, ContextRenderer and KV-cache prefix stability."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.agent.context import (
    CONTEXT_UPDATES_KEY,
    ContextAssembler,
    ContextBuilder,
    ContextRenderer,
    DirectoryPromptLoader,
    PromptError,
)
from app.agent.runtime.session_state import AgentSessionState, AgentTurn
from app.agent.skills.config import SkillConfig
from app.agent.skills.registry import SkillRegistry
from app.agent.subagents.roster import AgentDefinition


class _DictSnapshotProvider:
    def __init__(self, name: str = "generic_state") -> None:
        self.name = name

    def snapshot(
        self,
        *,
        state: AgentSessionState,
        request: Any,
        subagent: AgentDefinition,
        trigger: str,
    ) -> dict[str, Any]:
        _ = (subagent, trigger)
        result: dict[str, Any] = {}
        env = state.working_memory.get("env")
        if isinstance(env, dict):
            result.update(env)
        if isinstance(request, dict) and request.get("locale"):
            result["locale"] = request["locale"]
        return result


def _setup_prompts(tmp_path: Path) -> Path:
    prompt_root = tmp_path / "prompts"
    prompt_root.mkdir()
    (prompt_root / "system_base.md").write_text("base prompt", encoding="utf-8")
    (prompt_root / "main_agent.md").write_text("main prompt", encoding="utf-8")
    (prompt_root / "helper_worker.md").write_text("worker secret prompt", encoding="utf-8")
    return prompt_root


def test_context_assembler_alias_and_static_instructions_never_load_worker_prompt(tmp_path: Path) -> None:
    prompt_root = _setup_prompts(tmp_path)
    skill_root = tmp_path / "skills"
    skill_root.mkdir()
    (skill_root / "alpha-guide").mkdir()
    (skill_root / "alpha-guide" / "SKILL.md").write_text(
        "---\nname: alpha-guide\ndescription: Read alpha results.\n---\nalpha body",
        encoding="utf-8",
    )

    assert ContextBuilder is ContextAssembler
    assembler = ContextAssembler(
        prompt_loader=DirectoryPromptLoader([prompt_root], base_prompt="system_base.md"),
        skill_registry=SkillRegistry(SkillConfig(roots=[skill_root])),
        history_turn_limit=6,
    )
    main_agent = AgentDefinition(
        name="main_agent",
        prompt="main_agent.md",
        allowed_tools=(),
        role="entry",
        workers=("helper_worker",),
    )

    state_a = AgentSessionState(session_id="s_one", turn_index=1, turns=[AgentTurn(role="user", content="hello")])
    state_b = AgentSessionState(
        session_id="s_two",
        turn_index=5,
        working_memory={"env": {"region": "north"}},
        turns=[AgentTurn(role="user", content="different message")],
    )
    # Loading a skill in execution must not mutate system instructions.
    state_b.skill_execution.load(
        SkillRegistry(SkillConfig(roots=[skill_root])),
        agent_name="main_agent",
        name="alpha-guide",
        path="SKILL.md",
    )

    ctx_a = assembler.build(session_state=state_a, request={"message": "hello"}, subagent=main_agent)
    ctx_b = assembler.build(session_state=state_b, request={"message": "different"}, subagent=main_agent)

    assert ctx_a.instructions == ctx_b.instructions
    assert "base prompt" in ctx_a.instructions
    assert "main prompt" in ctx_a.instructions
    assert "Available skills (JSON):" in ctx_a.instructions
    assert '"name":"alpha-guide"' in ctx_a.instructions
    assert "alpha body" not in ctx_a.instructions
    assert "worker secret prompt" not in ctx_a.instructions
    assert "s_one" not in ctx_a.instructions
    assert "Runtime state" not in ctx_a.instructions


def test_context_assembler_passes_through_model_transcripts(tmp_path: Path) -> None:
    prompt_root = _setup_prompts(tmp_path)
    assembler = ContextAssembler(
        prompt_loader=DirectoryPromptLoader([prompt_root], base_prompt="system_base.md"),
        skill_registry=None,
        history_turn_limit=10,
    )
    state = AgentSessionState(
        session_id="s_transcript",
        active_subagent="main_agent",
        turns=[
            AgentTurn(role="user", content="find item"),
            AgentTurn(
                role="assistant",
                content="",
                agent="main_agent",
                payload={
                    "model": {
                        "transcript": {
                            "chat_message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {"name": "lookup", "arguments": "{}"},
                                    }
                                ],
                            },
                            "responses_output": [
                                {
                                    "type": "function_call",
                                    "call_id": "call_1",
                                    "name": "lookup",
                                    "arguments": "{}",
                                }
                            ],
                        }
                    }
                },
            ),
            AgentTurn(
                role="tool",
                name="lookup",
                call_id="call_1",
                content='{"total": 0}',
            ),
        ],
    )

    context = assembler.build(
        session_state=state,
        request={},
        subagent=AgentDefinition(name="main_agent", prompt="main_agent.md", allowed_tools=(), role="entry"),
    )

    assistant_message = context.messages[1]
    assert assistant_message["chat_message"]["tool_calls"][0]["id"] == "call_1"
    assert assistant_message["responses_output"][0]["call_id"] == "call_1"
    assert context.messages[2] == {
        "role": "tool",
        "content": '{"total": 0}',
        "name": "lookup",
        "tool_call_id": "call_1",
    }


def test_context_renderer_emits_only_changed_keys_and_preserves_prefix_across_steps(tmp_path: Path) -> None:
    prompt_root = _setup_prompts(tmp_path)
    assembler = ContextAssembler(
        prompt_loader=DirectoryPromptLoader([prompt_root], base_prompt="system_base.md"),
        history_turn_limit=10,
    )
    renderer = ContextRenderer(snapshot_fn=_DictSnapshotProvider().snapshot)
    main_agent = AgentDefinition(name="main_agent", prompt="main_agent.md", allowed_tools=(), role="entry")
    state = AgentSessionState(session_id="s_prefix", working_memory={"env": {"location": {"lng": 121.4, "lat": 31.2}}})

    # Turn 1 user message receives initial external state delta.
    u1_updates = renderer.capture_updates(
        state=state,
        request={"locale": "zh-CN"},
        subagent=main_agent,
        scope="conversation",
        trigger="user_turn",
    )
    assert u1_updates == [
        'runtime_state.locale has updated:"zh-CN"',
        'runtime_state.location has updated:{"lat":31.2,"lng":121.4}',
    ]
    state.turns.append(AgentTurn(role="user", content="first question", payload={CONTEXT_UPDATES_KEY: u1_updates}))
    ctx_step1 = assembler.build(session_state=state, request={"locale": "zh-CN"}, subagent=main_agent)
    # Persisted turn.content remains clean for UI while model message gets [context_updates].
    assert state.turns[0].content == "first question"
    assert ctx_step1.messages[0]["content"].startswith("[context_updates]\nruntime_state.locale has updated:")
    assert ctx_step1.messages[0]["content"].endswith("\n\nfirst question")

    # Step 2: tool mutates only `summary`; location and locale stay unchanged and are not repeated.
    state.working_memory["env"]["summary"] = {"count": 3}
    t1_updates = renderer.capture_updates(
        state=state,
        request={"locale": "zh-CN"},
        subagent=main_agent,
        scope="conversation",
        trigger="tool_result",
    )
    assert t1_updates == ['runtime_state.summary has updated:{"count":3}']
    state.turns.append(AgentTurn(role="assistant", content="calling tool"))
    state.turns.append(
        AgentTurn(
            role="tool",
            name="lookup",
            call_id="c1",
            content='{"ok":true}',
            payload={CONTEXT_UPDATES_KEY: t1_updates},
        )
    )
    ctx_step2 = assembler.build(session_state=state, request={"locale": "zh-CN"}, subagent=main_agent)

    # Strict append-only prefix invariant: instructions and every prior message are byte-identical!
    assert ctx_step2.instructions == ctx_step1.instructions
    assert ctx_step2.messages[: len(ctx_step1.messages)] == ctx_step1.messages
    assert 'runtime_state.summary has updated:{"count":3}' in ctx_step2.messages[-1]["content"]
    assert "runtime_state.location" not in ctx_step2.messages[-1]["content"]

    # Turn 2 with unchanged environment emits zero updates.
    u2_updates = renderer.capture_updates(
        state=state,
        request={"locale": "zh-CN"},
        subagent=main_agent,
        scope="conversation",
        trigger="user_turn",
    )
    assert u2_updates == []
    state.turns.append(AgentTurn(role="assistant", content="done", payload={"final": True}))
    state.turns.append(AgentTurn(role="user", content="follow up"))
    ctx_turn2 = assembler.build(session_state=state, request={"locale": "zh-CN"}, subagent=main_agent)
    assert ctx_turn2.instructions == ctx_step2.instructions
    assert ctx_turn2.messages[: len(ctx_step2.messages)] == ctx_step2.messages
    assert ctx_turn2.messages[-1] == {"role": "user", "content": "follow up"}


def test_context_renderer_forks_initial_state_to_worker_and_diffs_back_on_commit(tmp_path: Path) -> None:
    prompt_root = _setup_prompts(tmp_path)
    assembler = ContextAssembler(
        prompt_loader=DirectoryPromptLoader([prompt_root], base_prompt="system_base.md"),
        history_turn_limit=10,
    )
    renderer = ContextRenderer(snapshot_fn=_DictSnapshotProvider().snapshot)
    main_agent = AgentDefinition(name="main_agent", prompt="main_agent.md", allowed_tools=(), role="entry")
    worker_agent = AgentDefinition(name="helper_worker", prompt="helper_worker.md", allowed_tools=(), role="worker")

    parent = AgentSessionState(session_id="s_fork", working_memory={"env": {"location": {"lat": 31.2, "lng": 121.4}}})
    renderer.capture_updates(
        state=parent,
        request={"locale": "zh-CN"},
        subagent=main_agent,
        scope="conversation",
        trigger="user_turn",
    )

    worker = AgentSessionState(session_id="s_fork", working_memory={"env": {"location": {"lat": 31.2, "lng": 121.4}}})
    forked = renderer.fork_for_worker(
        parent_state=parent,
        worker_state=worker,
        request={"locale": "zh-CN"},
        worker_subagent=worker_agent,
    )
    assert forked == [
        'runtime_state.locale has updated:"zh-CN"',
        'runtime_state.location has updated:{"lat":31.2,"lng":121.4}',
    ]
    worker.turns.append(
        AgentTurn(role="user", content="run task", scope="worker", payload={CONTEXT_UPDATES_KEY: forked})
    )
    worker_step1 = assembler.build(session_state=worker, request={"locale": "zh-CN"}, subagent=worker_agent)
    assert "worker secret prompt" in worker_step1.instructions

    # Unchanged forked keys produce no delta on worker tool step; only new key emits.
    worker.working_memory["env"]["items"] = [1, 2]
    worker_delta = renderer.capture_updates(
        state=worker,
        request={"locale": "zh-CN"},
        subagent=worker_agent,
        scope="worker",
        trigger="tool_result",
    )
    assert worker_delta == ["runtime_state.items has updated:[1,2]"]

    # After worker promotes `items` back to parent, parent only receives `items` delta.
    parent.working_memory["env"]["items"] = [1, 2]
    parent_delta = renderer.capture_updates(
        state=parent,
        request={"locale": "zh-CN"},
        subagent=main_agent,
        scope="conversation",
        trigger="tool_result",
    )
    assert parent_delta == ["runtime_state.items has updated:[1,2]"]


def test_entry_agent_sees_worker_results_only_through_its_envelope(tmp_path: Path) -> None:
    prompt_root = _setup_prompts(tmp_path)
    assembler = ContextAssembler(
        prompt_loader=DirectoryPromptLoader([prompt_root], base_prompt="system_base.md"),
        history_turn_limit=6,
    )
    state = AgentSessionState(
        session_id="s_scope",
        active_subagent="main_agent",
        turns=[
            AgentTurn(role="user", content="run task"),
            AgentTurn(
                role="tool",
                name="worker_inner_tool",
                call_id="call_worker_inner",
                content='{"internal": true}',
                agent="helper_worker",
                scope="worker",
                worker_run_id="wrk_2",
            ),
            AgentTurn(
                role="tool",
                name="invoke_worker",
                call_id="call_worker",
                content='{"worker": "helper_worker", "status": "completed", "summary": "done"}',
                agent="main_agent",
            ),
        ],
    )

    context = assembler.build(
        session_state=state,
        request={},
        subagent=AgentDefinition(name="main_agent", prompt="main_agent.md", allowed_tools=(), role="entry"),
    )
    tool_messages = [message for message in context.messages if message["role"] == "tool"]
    assert [message.get("tool_call_id") for message in tool_messages] == ["call_worker"]
    assert "call_worker_inner" not in json.dumps(context.messages)


def test_tool_results_are_capped_while_preserving_appended_context_updates(tmp_path: Path) -> None:
    prompt_root = _setup_prompts(tmp_path)
    assembler = ContextAssembler(prompt_loader=DirectoryPromptLoader([prompt_root]), history_turn_limit=6)
    huge = {"data": ["x" * 100] * 400}
    state = AgentSessionState(
        session_id="s_cap",
        turns=[
            AgentTurn(role="user", content="q"),
            AgentTurn(
                role="tool",
                name="big_tool",
                call_id="call_big",
                content=json.dumps(huge),
                payload={
                    "status": "completed",
                    CONTEXT_UPDATES_KEY: ['runtime_state.summary has updated:{"kept":true}'],
                },
            ),
        ],
    )

    context = assembler.build(
        session_state=state,
        request={},
        subagent=AgentDefinition(name="main_agent", prompt="main_agent.md", allowed_tools=(), role="entry"),
    )
    tool_message = next(message for message in context.messages if message["role"] == "tool")
    assert "omitted" in tool_message["content"]
    assert 'runtime_state.summary has updated:{"kept":true}' in tool_message["content"]


def test_history_chunked_pruning_pins_prefix_across_turns(tmp_path: Path) -> None:
    prompt_root = _setup_prompts(tmp_path)
    assembler = ContextAssembler(
        prompt_loader=DirectoryPromptLoader([prompt_root]),
        history_turn_limit=8,
        history_prune_target=4,
    )
    turns: list[AgentTurn] = []
    for index in range(1, 7):
        turns.append(AgentTurn(role="user", content=f"u{index}"))
        turns.append(AgentTurn(role="assistant", content=f"a{index}", payload={"final": True}))
    # 10 turns (overflow=2, stride=4 -> start=4) and 12 turns (overflow=4, stride=4 -> start=4)
    # must start at the exact same turn so prefix cache stays valid across those steps!
    dropped_10, window_10 = assembler._partition_turns(turns[:10], scope="conversation")
    dropped_12, window_12 = assembler._partition_turns(turns[:12], scope="conversation")
    assert [t.content for t in dropped_10] == ["u1", "a1", "u2", "a2"]
    assert dropped_12 == dropped_10
    assert window_10[0].content == "u3"
    assert window_12[0].content == "u3"
    assert window_12[: len(window_10)] == window_10


def test_context_renderer_emits_null_on_cleared_keys_and_isolates_snapshot_errors() -> None:
    main_agent = AgentDefinition(name="main_agent", prompt="main_agent.md", allowed_tools=(), role="entry")
    state = AgentSessionState(session_id="s_clear")

    payload: dict[str, Any] = {"filters": {"city": "sh"}, "route": {"distance_m": 500}}
    should_fail = False

    def _snapshot(*, state, request, subagent, trigger):
        _ = (state, request, subagent, trigger)
        if should_fail:
            raise RuntimeError("broken provider")
        return dict(payload)

    renderer = ContextRenderer(snapshot_fn=_snapshot)
    first = renderer.capture_updates(
        state=state,
        request={},
        subagent=main_agent,
        scope="conversation",
        trigger="user_turn",
    )
    assert first == [
        'runtime_state.filters has updated:{"city":"sh"}',
        'runtime_state.route has updated:{"distance_m":500}',
    ]

    # Snapshot failure must degrade cleanly to [] without corrupting the cursor.
    should_fail = True
    failed = renderer.capture_updates(
        state=state,
        request={},
        subagent=main_agent,
        scope="conversation",
        trigger="tool_result",
    )
    assert failed == []
    should_fail = False

    # Returning non-Mapping (e.g. None) or an unserializable circular value must
    # also degrade cleanly without emitting bogus `null` clears for previous keys.
    none_renderer = ContextRenderer(snapshot_fn=lambda **_: None)  # type: ignore[arg-type, return-value]
    assert (
        none_renderer.capture_updates(
            state=state,
            request={},
            subagent=main_agent,
            scope="conversation",
            trigger="tool_result",
        )
        == []
    )
    cycle: dict[str, Any] = {}
    cycle["self"] = cycle
    cycle_renderer = ContextRenderer(snapshot_fn=lambda **_: {"bad": cycle})
    assert (
        cycle_renderer.capture_updates(
            state=state,
            request={},
            subagent=main_agent,
            scope="conversation",
            trigger="tool_result",
        )
        == []
    )
    assert set(state.working_memory["_context_snapshots"]["conversation"]) == {"filters", "route"}

    # Clearing `filters` emits explicit `null`; unchanged `route` stays silent.
    payload.pop("filters")
    cleared = renderer.capture_updates(
        state=state,
        request={},
        subagent=main_agent,
        scope="conversation",
        trigger="user_turn",
    )
    assert cleared == ["runtime_state.filters has updated:null"]

    # Re-emitting when unchanged produces nothing; reappearing key emits again.
    assert (
        renderer.capture_updates(
            state=state,
            request={},
            subagent=main_agent,
            scope="conversation",
            trigger="user_turn",
        )
        == []
    )
    payload["filters"] = {"city": "bj"}
    reappeared = renderer.capture_updates(
        state=state,
        request={},
        subagent=main_agent,
        scope="conversation",
        trigger="user_turn",
    )
    assert reappeared == ['runtime_state.filters has updated:{"city":"bj"}']


def test_chunked_pruning_carries_forward_active_state_without_breaking_prefix_plateau(tmp_path: Path) -> None:
    prompt_root = _setup_prompts(tmp_path)
    assembler = ContextAssembler(
        prompt_loader=DirectoryPromptLoader([prompt_root]),
        history_turn_limit=6,
        history_prune_target=4,
    )
    main_agent = AgentDefinition(name="main_agent", prompt="main_agent.md", allowed_tools=(), role="entry")
    turns = [
        AgentTurn(
            role="user",
            content="u1",
            payload={
                CONTEXT_UPDATES_KEY: [
                    'runtime_state.location has updated:{"lat":31.2,"lng":121.4}',
                    'runtime_state.filters has updated:{"city":"sh"}',
                    'runtime_state.route has updated:{"m":100}',
                ]
            },
        ),
        AgentTurn(
            role="tool",
            name="clear_route",
            call_id="c0",
            content="{}",
            payload={CONTEXT_UPDATES_KEY: ["runtime_state.route has updated:null"]},
        ),
        AgentTurn(role="assistant", content="a1", payload={"final": True}),
        AgentTurn(
            role="user",
            content="u2",
            payload={CONTEXT_UPDATES_KEY: ['runtime_state.filters has updated:{"city":"bj"}']},
        ),
        AgentTurn(role="assistant", content="a2", payload={"final": True}),
        AgentTurn(role="user", content="u3"),
        AgentTurn(role="assistant", content="a3", payload={"final": True}),
        AgentTurn(role="user", content="u4"),
        AgentTurn(role="assistant", content="a4", payload={"final": True}),
        AgentTurn(role="user", content="u5"),
    ]
    # 9 turns (overflow=3, stride=2 -> raw start=4 -> walks back to index 3 = u2):
    # u1..a1 are dropped. `location` is carried forward onto u2, `route` was
    # cleared (not carried), and `filters` uses u2's own newer update.
    ctx_9 = assembler.build(
        session_state=AgentSessionState(session_id="s_carry", turns=turns[:9]),
        request={},
        subagent=main_agent,
    )
    first_msg = ctx_9.messages[0]["content"]
    assert 'runtime_state.location has updated:{"lat":31.2,"lng":121.4}' in first_msg
    assert 'runtime_state.filters has updated:{"city":"bj"}' in first_msg
    assert '{"city":"sh"}' not in first_msg
    assert "runtime_state.route" not in first_msg

    # 10 turns stays on the exact same chunk plateau (raw start=4 -> index 3 = u2),
    # so the entire carried prefix stays byte-identical!
    ctx_10 = assembler.build(
        session_state=AgentSessionState(session_id="s_carry", turns=turns[:10]),
        request={},
        subagent=main_agent,
    )
    assert ctx_10.messages[: len(ctx_9.messages)] == ctx_9.messages


def test_single_long_user_turn_is_not_split_during_pruning_and_read_skill_is_untruncated(tmp_path: Path) -> None:
    prompt_root = _setup_prompts(tmp_path)
    assembler = ContextAssembler(prompt_loader=DirectoryPromptLoader([prompt_root]), history_turn_limit=4)
    main_agent = AgentDefinition(name="main_agent", prompt="main_agent.md", allowed_tools=(), role="entry")
    large_skill_body = "S" * 10000
    turns = [
        AgentTurn(role="user", content="long turn"),
        AgentTurn(role="assistant", content="step1"),
        AgentTurn(role="tool", name="read_skill", call_id="c1", content=large_skill_body),
        AgentTurn(role="assistant", content="step2"),
        AgentTurn(role="tool", name="lookup", call_id="c2", content="{}"),
        AgentTurn(role="assistant", content="step3"),
    ]
    ctx = assembler.build(
        session_state=AgentSessionState(session_id="s_long", turns=turns),
        request={},
        subagent=main_agent,
    )
    assert ctx.messages[0]["role"] == "user"
    assert len(ctx.messages) == 6
    skill_msg = next(msg for msg in ctx.messages if msg.get("name") == "read_skill")
    assert skill_msg["content"] == large_skill_body


def test_fork_for_worker_trusts_empty_domain_snapshot_instead_of_leaking_parent_cursor() -> None:
    worker_agent = AgentDefinition(name="helper_worker", prompt="helper_worker.md", allowed_tools=(), role="worker")
    parent = AgentSessionState(
        session_id="s_nofallback",
        working_memory={"_context_snapshots": {"conversation": {"stale_key": '{"old":true}'}}},
    )
    worker = AgentSessionState(session_id="s_nofallback")
    renderer = ContextRenderer(snapshot_fn=lambda **_: {})

    forked = renderer.fork_for_worker(
        parent_state=parent,
        worker_state=worker,
        request={},
        worker_subagent=worker_agent,
    )
    assert forked == []
    assert worker.working_memory["_context_snapshots"]["worker"] == {}


def test_prompt_loader_searches_plugin_directories_in_order(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (second / "main_agent.md").write_text("second", encoding="utf-8")
    (first / "system_base.md").write_text("base", encoding="utf-8")
    loader = DirectoryPromptLoader([first, second], base_prompt="system_base.md")

    assert loader.base_prompt() == "base"
    assert loader.load("main_agent.md") == "second"
    for name in ("missing.md", "../outside.md", str(second / "main_agent.md")):
        with pytest.raises(PromptError, match=r"^prompt_not_found$"):
            loader.load(name)
