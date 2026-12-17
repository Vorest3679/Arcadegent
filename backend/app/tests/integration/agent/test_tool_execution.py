"""Tool execution (plan 4, stage 4): per-call tasks, hooks and execution modes."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.agent.llm.provider_adapter import ModelToolCall
from app.agent.skills.execution import SkillExecution
from app.agent.tools.base import ProviderExecutionResult, ToolArgumentPreparationError, ToolDescriptor
from app.agent.tools.builtin import BuiltinToolProvider
from app.agent.tools.execution import ToolDispatcher, ToolTask
from app.agent.tools.local import LocalToolProvider
from app.agent.tools.permission import ToolPermissionChecker
from app.agent.tools.registry import ToolRegistry


class _Tools:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()

    async def get_tools(self) -> dict[str, ToolDescriptor]:
        return {
            name: ToolDescriptor(
                name=name,
                description=name,
                input_schema={"type": "object"},
                execution_mode="parallel" if name == "parallel_echo" else "exclusive",
            )
            for name in ("echo", "parallel_echo", "slow", "fail")
        }

    async def execute(self, *, tool_name: str, raw_arguments: dict[str, Any], validated_arguments: Any = None):
        if tool_name == "slow":
            self.started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled.set()
                raise
        if tool_name == "fail":
            return ProviderExecutionResult(
                status="failed",
                output={"error": {"message": "nope"}},
                error_message="nope",
            )
        return ProviderExecutionResult(status="completed", output={"echo": raw_arguments})

    async def refresh(self) -> None:
        return None

    def health(self) -> dict[str, Any]:
        return {}


class _RecordingHooks:
    def __init__(self) -> None:
        self.before_tasks: list[ToolTask] = []
        self.after_tasks: list[ToolTask] = []
        self.after_results: list[Any] = []
        self.commit_tasks: list[ToolTask] = []
        self.commit_results: list[Any] = []

    async def before(self, task: ToolTask) -> None:
        self.before_tasks.append(task)

    def on_update(self, task: ToolTask, partial: dict[str, Any]) -> None:
        raise AssertionError("no partial tool output is published yet")

    async def after(self, task: ToolTask, result: Any) -> Any:
        self.after_tasks.append(task)
        self.after_results.append(result)
        return result

    async def commit(self, task: ToolTask, result: Any) -> Any:
        self.commit_tasks.append(task)
        self.commit_results.append(result)
        return result


def _registry(provider: Any | None = None) -> ToolRegistry:
    return ToolRegistry(
        providers={"execution_test": provider or _Tools()},
        permission_checker=ToolPermissionChecker(),
        local_provider=LocalToolProvider(),
    )


def _call(name: str, **arguments: Any) -> ModelToolCall:
    return ModelToolCall(call_id=f"call_{name}", name=name, arguments=arguments)


def test_dispatcher_settles_each_call_as_a_task_and_keeps_evidence() -> None:
    hooks = _RecordingHooks()
    dispatcher = ToolDispatcher(tool_registry=_registry(), hooks=hooks)

    result = asyncio.run(
        dispatcher.execute(
            _call("echo", value=1),
            session_id="s_test",
            runtime_context={"k": 1},
            allowed_tools=["echo"],
            agent_name="main_agent",
            skill_execution=SkillExecution(),
        )
    )

    assert result.status == "completed"
    assert result.output == {"echo": {"value": 1}}
    task = hooks.before_tasks[0]
    assert task is hooks.after_tasks[0]
    assert task is hooks.commit_tasks[0]
    assert hooks.after_results == [result]
    assert hooks.commit_results == [result]
    assert isinstance(task.task, asyncio.Task) and task.task.done()
    assert task.agent_name == "main_agent"
    assert task.finalized
    assert task.prepared_args == {"value": 1}
    assert task.argument_evidence["prepared_arguments"] == {"value": 1}
    assert task.argument_evidence["preparation_error"] is None


def test_dispatcher_reports_preparation_failure_as_a_failed_result() -> None:
    registry = _registry()

    async def broken(**kwargs: Any) -> None:
        raise ValueError("bad args")

    registry.prepare_arguments = broken  # type: ignore[method-assign]
    hooks = _RecordingHooks()
    dispatcher = ToolDispatcher(tool_registry=registry, hooks=hooks)

    result = asyncio.run(
        dispatcher.execute(
            _call("echo", value=1),
            session_id="s_test",
            runtime_context={},
            allowed_tools=["echo"],
            agent_name="main_agent",
            skill_execution=SkillExecution(),
        )
    )

    task = hooks.before_tasks[0]
    assert result.status == "failed"
    assert result.output["error"]["type"] == "argument_preparation_error"
    assert task.preparation_error == "ValueError: bad args"
    # Preparation failures keep the parsed arguments as the attempted payload.
    assert task.argument_evidence["prepared_arguments"] == {"value": 1}
    assert task.argument_evidence["preparation_error"] == "ValueError: bad args"


def test_prepare_failure_logs_the_safe_reason(caplog: pytest.LogCaptureFixture) -> None:
    registry = _registry()

    async def broken(**kwargs: Any) -> None:
        raise ToolArgumentPreparationError("no current-turn search candidates are available")

    registry.prepare_arguments = broken  # type: ignore[method-assign]
    dispatcher = ToolDispatcher(tool_registry=registry, hooks=_RecordingHooks())

    with caplog.at_level("WARNING", logger="app.agent.tools.execution"):
        result = asyncio.run(
            dispatcher.execute(
                _call("echo", value=1),
                session_id="s_test",
                runtime_context={},
                allowed_tools=["echo"],
                agent_name="main_agent",
                skill_execution=SkillExecution(),
            )
        )

    assert result.status == "failed"
    messages = [record.getMessage() for record in caplog.records if record.name == "app.agent.tools.execution"]
    assert any(
        "tool.prepare_failed" in message
        and "error_type=ToolArgumentPreparationError" in message
        and "error_message=no current-turn search candidates are available" in message
        for message in messages
    )


def test_prepare_failure_does_not_log_unexpected_error_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    registry = _registry()

    async def broken(**kwargs: Any) -> None:
        raise RuntimeError("upstream key=secret-value")

    registry.prepare_arguments = broken  # type: ignore[method-assign]
    dispatcher = ToolDispatcher(tool_registry=registry, hooks=_RecordingHooks())

    with caplog.at_level("WARNING", logger="app.agent.tools.execution"):
        asyncio.run(
            dispatcher.execute(
                _call("echo", value=1),
                session_id="s_test",
                runtime_context={},
                allowed_tools=["echo"],
                agent_name="main_agent",
                skill_execution=SkillExecution(),
            )
        )

    messages = [record.getMessage() for record in caplog.records if record.name == "app.agent.tools.execution"]
    assert messages
    assert all("secret-value" not in message for message in messages)
    assert any("error_type=RuntimeError" in message and "error_message=ref:" in message for message in messages)


def test_cancelling_a_settled_call_cancels_the_running_tool_task() -> None:
    async def scenario() -> None:
        provider = _Tools()
        dispatcher = ToolDispatcher(tool_registry=_registry(provider), hooks=_RecordingHooks())
        task = await dispatcher.submit(
            _call("slow"),
            session_id="s_test",
            runtime_context={},
            allowed_tools=["slow"],
            agent_name="main_agent",
            skill_execution=SkillExecution(),
        )
        settle = asyncio.create_task(dispatcher.settle(task))
        await asyncio.wait_for(provider.started.wait(), timeout=5)

        settle.cancel()
        with pytest.raises(asyncio.CancelledError):
            await settle

        assert provider.cancelled.is_set()
        assert task.task is not None and task.task.done()
        await asyncio.sleep(0)
        assert [item for item in asyncio.all_tasks() if item is not asyncio.current_task() and not item.done()] == []

    asyncio.run(scenario())


class _AfterRaisesHooks(_RecordingHooks):
    async def after(self, task: ToolTask, result: Any) -> Any:
        raise RuntimeError("after boom")


def test_cancel_preserves_a_real_task_error_instead_of_cancelling() -> None:
    async def scenario() -> None:
        dispatcher = ToolDispatcher(
            tool_registry=_registry(),
            hooks=_AfterRaisesHooks(),
        )
        task = await dispatcher.submit(
            _call("echo", value=1),
            session_id="s_test",
            runtime_context={},
            allowed_tools=["echo"],
            agent_name="main_agent",
            skill_execution=SkillExecution(),
        )
        while task.task is not None and not task.task.done():
            await asyncio.sleep(0)

        result = await dispatcher.cancel(task)

        assert result.status == "failed"
        assert result.output["error"]["type"] == "tool_execution_error"
        assert "after boom" in (result.error_message or "")
        assert task.cancelled is False
        assert task.finalized

    asyncio.run(scenario())


def test_registry_reports_declared_execution_mode() -> None:
    registry = _registry()

    async def modes() -> tuple[str, str, str]:
        return (
            await registry.execution_mode("echo"),
            await registry.execution_mode("parallel_echo"),
            await registry.execution_mode("missing_tool"),
        )

    assert asyncio.run(modes()) == ("exclusive", "parallel", "exclusive")


def test_builtin_tools_declare_parallel_only_for_the_safe_reads() -> None:
    tools = asyncio.run(BuiltinToolProvider().get_tools())

    # Stage 7 prerequisites are in place: skill snapshots are locked and worker
    # slots keep the most recent running worker, so these three can overlap.
    # The agent manifest now holds only the generic tools (plan 5, stage 2b).
    # ``web_fetch`` performs external I/O and stays exclusive.
    assert set(tools) == {"invoke_worker", "list_skills", "read_skill", "web_fetch"}
    parallel = {name for name, tool in tools.items() if tool.execution_mode == "parallel"}
    assert parallel == {"invoke_worker", "list_skills", "read_skill"}
    assert tools["web_fetch"].execution_mode == "exclusive"


def test_arcade_tools_stay_exclusive() -> None:
    from app.domain.arcade.tools import arcade_tool_specs

    modes = {spec.name: spec.execution_mode for spec in arcade_tool_specs()}
    assert modes == dict.fromkeys(
        ["db_query_tool", "geo_resolve_tool", "place_geocode_tool", "route_plan_tool", "summary_tool", "result_selection_tool"],
        "exclusive",
    )


def test_builtin_manifest_metadata_is_plain_data_and_services_come_from_the_host(tmp_path: Path) -> None:
    tool = {
        "name": "list_skills",
        "description": "list skills",
        "executor": "app.agent.tools.builtin.executors.skills:list_skills",
        "input_schema": {"type": "object"},
        "metadata": {"guide": {"path": "docs/guide.md"}, "owner": "tests"},
    }
    (tmp_path / "list_skills.json").write_text(json.dumps(tool), encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps({"tools": ["list_skills.json"]}), encoding="utf-8")

    # No path/env/ref resolution: metadata is copied as given (plan 5, D7).
    provider = BuiltinToolProvider(manifest_path=tmp_path / "manifest.json", services={"skill_registry": object()})
    assert asyncio.run(provider.get_tools())["list_skills"].metadata == tool["metadata"]
    assert provider.health()["services"] == ["skill_registry"]


def test_builtin_manifest_rejects_a_services_section(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text(
        json.dumps({"services": {"x": {"factory": "builtins:dict"}}, "tools": []}), encoding="utf-8"
    )

    # Services are built by the host and passed in code; a manifest that still
    # declares factories fails loudly instead of being silently ignored.
    with pytest.raises(ValueError, match="unsupported_builtin_tool_manifest_keys:services"):
        BuiltinToolProvider(manifest_path=tmp_path / "manifest.json")
