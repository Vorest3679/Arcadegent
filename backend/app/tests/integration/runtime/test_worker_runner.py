"""Worker dispatch (plan 4, stage 4): run/commit split and cancellation cleanup."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.agent.runtime.agent_loop import LoopOutcome, LoopSpec
from app.agent.runtime.budget import RunBudget
from app.agent.artifacts.sink import ArtifactSink
from app.agent.runtime.domain_port import BaseTurnDomain
from app.agent.runtime.kernel import AgentKernel, TurnInput
from app.agent.runtime.lifecycle import AgentEnvironment, LifecycleContext
from app.agent.runtime.session_state import (
    AgentSessionState,
    AgentTurn,
    ensure_working_memory_shape,
    set_working_memory_artifact,
)
from app.agent.runtime.worker_runner import WorkerRunner
from app.agent.subagents.agent_node import AgentNode
from app.agent.subagents.roster import AgentDefinition
from app.agent.tools.base import ProviderExecutionResult, ToolDescriptor
from app.agent.tools.execution import CAP_SPAWN_AGENT
from app.agent.tools.local import LocalToolProvider
from app.agent.tools.permission import ToolPermissionChecker
from app.agent.tools.registry import ToolRegistry
from app.domain.arcade.domain import ArcadeTurnDomain
from app.protocol.messages import ChatRequest
from app.session.events import RunEvent
from app.session.injector import CollectingPublisher
from backend.app.tests.integration.support._runtime_kernel_test_support import (
    _ContextBuilder,
    _Provider,
    _Store,
    _call,
    _run,
    _runtime,
    _text,
)

_TOOLS = ("spawn", "echo", "block")


class _SubAgents:
    entry_name = "main_agent"

    def get(self, name: str) -> AgentDefinition:
        return AgentDefinition(name=name, prompt="fixture.md", allowed_tools=list(_TOOLS))  # type: ignore[arg-type]

    def node(self, name: str) -> AgentNode:
        is_main = name == "main_agent"
        return AgentNode(
            profile=self.get(name),
            scope="conversation" if is_main else "worker",
            publish_text=is_main,
            spawnable=("helper_worker",) if is_main else (),
        )


class _Tools:
    _capabilities = {"spawn": (CAP_SPAWN_AGENT,)}

    def __init__(self) -> None:
        self.block_started = asyncio.Event()
        self.block_cancelled = asyncio.Event()

    async def get_tools(self) -> dict[str, ToolDescriptor]:
        return {
            name: ToolDescriptor(
                name=name,
                description=name,
                input_schema={"type": "object"},
                capabilities=self._capabilities.get(name, ()),
            )
            for name in _TOOLS
        }

    async def execute(self, *, tool_name: str, raw_arguments: dict[str, Any], validated_arguments: Any = None):
        if tool_name == "block":
            self.block_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.block_cancelled.set()
                raise
        if tool_name == "spawn":
            return ProviderExecutionResult(status="completed", output=dict(raw_arguments))
        return ProviderExecutionResult(status="completed", output={"echo": raw_arguments})

    async def refresh(self) -> None:
        return None

    def health(self) -> dict[str, Any]:
        return {}


def _kernel(tmp_path: Path, provider: _Provider, store: _Store, tools: _Tools) -> AgentKernel:
    registry = ToolRegistry(
        providers={"worker_runner_test": tools},
        permission_checker=ToolPermissionChecker(),
        local_provider=LocalToolProvider(),
    )
    return AgentKernel(
        context_builder=_ContextBuilder(),  # type: ignore[arg-type]
        subagent_builder=_SubAgents(),  # type: ignore[arg-type]
        tool_registry=registry,
        provider_adapter=provider,  # type: ignore[arg-type]
        session_store=store,  # type: ignore[arg-type]
        max_steps=4,
    )


def _turn(message: str = "go", *, session_id: str = "s_cancel") -> TurnInput:
    request = ChatRequest(session_id=session_id, message=message)
    return TurnInput(
        session_id=session_id,
        client_id=None,
        message=message,
        request=request,
        request_payload=request.model_dump(mode="json"),
    )


def test_worker_cancelled_while_a_tool_runs_restores_the_parent(tmp_path: Path) -> None:
    async def scenario() -> _Store:
        tools = _Tools()
        store = _Store()
        provider = _Provider([
            ("main_agent", _call("spawn", worker="helper_worker", task="do it")),
            ("helper_worker", _call("echo", value=1)),
            ("helper_worker", _call("block")),
        ])
        kernel = _kernel(tmp_path, provider, store, tools)
        run_task = asyncio.create_task(kernel.run_turn(_turn(), events=CollectingPublisher()))
        await asyncio.wait_for(tools.block_started.wait(), timeout=5)

        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task

        assert tools.block_cancelled.is_set()
        await asyncio.sleep(0)
        assert [
            item
            for item in asyncio.all_tasks()
            if item is not asyncio.current_task() and not item.done()
        ] == []
        return store

    store = asyncio.run(scenario())
    saved = store.states["s_cancel"]
    assert saved.active_subagent == "main_agent"
    # The session layer records the cancelled terminal state; the kernel does not.
    assert saved.status == "running"
    echo_turns = [turn for turn in saved.turns if turn.name == "echo" and turn.scope == "worker"]
    assert len(echo_turns) == 1
    assert not [turn for turn in saved.turns if turn.name == "block"]


async def _noop(ctx: LifecycleContext) -> None:
    return None


def _new_context(scope: Any, phase: Any, *, session_id: str, **kwargs: Any) -> LifecycleContext:
    return LifecycleContext(
        scope=scope,
        phase=phase,
        env=AgentEnvironment(provider=None, tools=None),
        session_id=session_id,
        **kwargs,
    )


def test_worker_runner_keeps_the_parent_clean_until_commit(tmp_path: Path) -> None:
    async def scenario() -> None:
        store = _Store()
        parent = AgentSessionState(session_id="s_parent", turn_index=1)
        parent.working_memory = ensure_working_memory_shape({})
        store.save_session(parent)

        async def fake_loop(spec: LoopSpec) -> LoopOutcome:
            spec.state.turns.append(
                AgentTurn(
                    role="tool",
                    content="echo done",
                    agent="helper_worker",
                    name="echo",
                    call_id="c1",
                    worker_run_id=spec.worker_run_id,
                    scope="worker",
                    payload={"argument_evidence": {}},
                )
            )
            spec.state.working_memory["usage_totals"] = {"calls": 1, "input_tokens": 3}
            return LoopOutcome(status="completed", text="worker text")

        runner = WorkerRunner(
            request=ChatRequest(session_id="s_parent", message="go"),
            request_payload={"message": "go"},
            domain=BaseTurnDomain(),
            session_store=store,  # type: ignore[arg-type]
            subagent_builder=_SubAgents(),  # type: ignore[arg-type]
            skill_registry=None,
            new_context=_new_context,
            emit=_noop,
            safe_emit=_noop,
            run_loop=fake_loop,
        )
        run = runner.prepare(
            parent_state=parent,
            worker_name="helper_worker",
            task="do it",
            budget=RunBudget(3),
        )
        await runner.run(run)

        assert parent.working_memory.get("worker_runs", []) == []
        assert not [turn for turn in parent.turns if turn.scope == "worker"]
        assert parent.working_memory.get("usage_totals") is None

        envelope = runner.commit(run)

        assert envelope["status"] == "completed"
        assert len(parent.working_memory["worker_runs"]) == 1
        assert parent.working_memory["usage_totals"]["calls"] == 1
        assert [turn.name for turn in parent.turns if turn.scope == "worker"] == ["echo"]
        assert parent.active_subagent == "main_agent"

        # Committing the same run twice must not duplicate evidence or the envelope.
        assert runner.commit(run) is envelope
        assert len(parent.working_memory["worker_runs"]) == 1
        assert [turn.name for turn in parent.turns if turn.scope == "worker"] == ["echo"]

    asyncio.run(scenario())


def test_parallel_worker_commits_keep_model_order_and_artifact_origin(tmp_path: Path) -> None:
    async def scenario() -> None:
        store = _Store()
        parent = AgentSessionState(session_id="s_parallel", turn_index=1)
        parent.working_memory = ensure_working_memory_shape({})
        store.save_session(parent)

        async def fake_loop(spec: LoopSpec) -> LoopOutcome:
            set_working_memory_artifact(
                spec.state.working_memory,
                "shops",
                [{"worker": spec.state.active_subagent}],
                turn_index=spec.state.turn_index,
                display=True,
                scope="session",
            )
            return LoopOutcome(
                status="completed",
                text=f"{spec.state.active_subagent} done",
            )

        runner = WorkerRunner(
            request=ChatRequest(session_id="s_parallel", message="go"),
            request_payload={"message": "go"},
            domain=BaseTurnDomain(),
            session_store=store,  # type: ignore[arg-type]
            subagent_builder=_SubAgents(),  # type: ignore[arg-type]
            skill_registry=None,
            new_context=_new_context,
            emit=_noop,
            safe_emit=_noop,
            run_loop=fake_loop,
        )
        spawnable = ("alpha_worker", "beta_worker")
        first = await runner.start(
            state=parent,
            worker_name="alpha_worker",
            task="first",
            spawnable=spawnable,
            budget=RunBudget(3),
        )
        second = await runner.start(
            state=parent,
            worker_name="beta_worker",
            task="second",
            spawnable=spawnable,
            budget=RunBudget(3),
        )
        assert parent.active_subagent == "beta_worker"

        await first.commit()

        # Alpha finished while beta is still running: beta stays active.
        assert parent.active_subagent == "beta_worker"

        await second.commit()

        assert parent.active_subagent == "main_agent"
        # Commits are in model order, so the later worker's value wins and its
        # run id is the recorded origin.
        assert parent.working_memory["artifacts"]["shops"] == [{"worker": "beta_worker"}]
        meta = parent.working_memory["artifact_meta"]["shops"]
        assert meta["source_run_id"] == second.run.run_id  # type: ignore[union-attr]
        assert [run["worker"] for run in parent.working_memory["worker_runs"]] == [
            "alpha_worker",
            "beta_worker",
        ]

    asyncio.run(scenario())


def test_stale_worker_snapshot_does_not_overwrite_a_sibling_update(tmp_path: Path) -> None:
    async def scenario() -> None:
        store = _Store()
        parent = AgentSessionState(session_id="s_stale", turn_index=1)
        parent.working_memory = ensure_working_memory_shape({
            "last_db_query": {"keyword": "old"},
            "provider": "amap",
            "last_route_endpoints": {
                "origin": {"lng": 1.0, "lat": 2.0},
                "destination": {"lng": 3.0, "lat": 4.0},
            },
        })
        store.save_session(parent)

        async def fake_loop(spec: LoopSpec) -> LoopOutcome:
            if spec.state.active_subagent == "beta_worker":
                spec.state.working_memory["last_db_query"] = {"keyword": "new"}
                spec.state.working_memory["provider"] = "google"
                spec.state.working_memory["last_route_endpoints"] = {
                    "origin": {"lng": 5.0, "lat": 6.0},
                    "destination": {"lng": 7.0, "lat": 8.0},
                }
            return LoopOutcome(status="completed", text=f"{spec.state.active_subagent} done")

        runner = WorkerRunner(
            request=ChatRequest(session_id="s_stale", message="go"),
            request_payload={"message": "go"},
            domain=ArcadeTurnDomain(),
            session_store=store,  # type: ignore[arg-type]
            subagent_builder=_SubAgents(),  # type: ignore[arg-type]
            skill_registry=None,
            new_context=_new_context,
            emit=_noop,
            safe_emit=_noop,
            run_loop=fake_loop,
        )
        spawnable = ("alpha_worker", "beta_worker")
        # Both workers mount while the parent still holds the old snapshot.
        stale = await runner.start(
            state=parent,
            worker_name="alpha_worker",
            task="read only",
            spawnable=spawnable,
            budget=RunBudget(3),
        )
        updating = await runner.start(
            state=parent,
            worker_name="beta_worker",
            task="query",
            spawnable=spawnable,
            budget=RunBudget(3),
        )

        # The sibling's newer values commit first; the stale worker commits last
        # and must not restore the values it merely inherited at mount.
        await updating.commit()
        await stale.commit()

        memory = parent.working_memory
        assert memory["last_db_query"] == {"keyword": "new"}
        assert memory["provider"] == "google"
        assert memory["last_route_endpoints"] == {
            "origin": {"lng": 5.0, "lat": 6.0},
            "destination": {"lng": 7.0, "lat": 8.0},
        }
        assert "_worker_mount_baseline" not in memory

    asyncio.run(scenario())


class _FailingPromotionSink(ArtifactSink):
    def promote(self, **kwargs):  # type: ignore[no-untyped-def]
        # Long enough to prove the client-visible ``tool.failed`` text is bounded.
        raise RuntimeError("promotion boom " + "x" * 500)


def test_worker_dispatch_exception_becomes_a_failed_tool_result(tmp_path: Path) -> None:
    store = _Store()
    provider = _Provider([
        ("main_agent", _call("spawn", worker="helper_worker", task="do it")),
        ("helper_worker", _text("worker text")),
        ("main_agent", _text("handled")),
    ])
    kernel = _kernel(tmp_path, provider, store, _Tools())
    kernel._artifacts = _FailingPromotionSink()

    result, events = _run(kernel, "go")

    # The worker exception is contained as a failed tool; the main agent recovers.
    assert result.text == "handled"
    assert RunEvent.TOOL_FAILED in events.names()
    assert RunEvent.WORKER_COMPLETED not in events.names()
    failed = next(data for name, data, _output_id in events.events if name == RunEvent.TOOL_FAILED)
    assert failed["tool"] == "spawn"
    assert failed["error"].startswith("RuntimeError: promotion boom")
    assert len(failed["error"]) <= 280 and failed["error"].endswith("...")

    saved = store.states["s_kernel"]
    assert saved.status == "completed"
    assert saved.active_subagent == "main_agent"
    spawn_turns = [turn for turn in saved.turns if turn.name == "spawn"]
    assert spawn_turns and spawn_turns[-1].payload["status"] == "failed"
    assert saved.working_memory["last_error"]["type"] == "worker_dispatch_error"


def test_session_saves_run_off_the_event_loop_and_skip_worker_start(tmp_path: Path) -> None:
    """Blocking stores (Supabase over sync HTTP) must not stall the event loop."""
    import threading

    class _ThreadRecordingStore(_Store):
        def __init__(self) -> None:
            super().__init__()
            self.saves: list[tuple[bool, str]] = []

        def get_or_create_session(self, session_id: str) -> AgentSessionState:
            assert threading.current_thread() is not threading.main_thread()
            return super().get_or_create_session(session_id)

        def save_session(self, state: AgentSessionState) -> None:
            self.saves.append((threading.current_thread() is threading.main_thread(), state.active_subagent))
            super().save_session(state)

    store = _ThreadRecordingStore()
    provider = _Provider([
        ("main_agent", _call("spawn", worker="helper_worker", task="do it")),
        ("helper_worker", _call("echo", value="x")),
        ("helper_worker", _text("worker text")),
        ("main_agent", _text("main done")),
    ])

    response, _events = _run(_runtime(tmp_path, provider, store), "go")

    assert response.text == "main done"
    assert store.saves, "the run must persist the session"
    assert not [save for save in store.saves if save[0]], "save_session ran on the event loop thread"
    # The worker start is a live UI transition, not a persisted state.
    assert "helper_worker" not in [active for _on_loop, active in store.saves]
    # user turn, worker commit, invoke_worker result, final state
    assert len(store.saves) == 4
