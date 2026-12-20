"""Unit tests for the run-bound event log."""

from __future__ import annotations

import asyncio

import pytest

from app.agent.runtime.events import domain_event
from app.session.events import AppEvent, ControlEvent, RunEvent, is_known_event
from app.session.run_log import HEARTBEAT, RunLog, StreamEvent


async def _collect(log: RunLog, session_id: str, run_id: str, *, after_id: int | None = None) -> list:
    items = []
    async for item in log.subscribe(session_id, run_id, after_id=after_id, heartbeat_seconds=0.05):
        items.append(item)
    return items


def test_events_are_numbered_per_run_and_replayed_after_cursor() -> None:
    async def scenario() -> None:
        log = RunLog()
        log.open("s1", "r1")
        channel = log.channel("s1", "r1")
        channel.publish("tool.started", {"tool": "db"})
        channel.publish("assistant.token", {"delta": "hi"}, output_id="o1")
        log.seal("s1", "r1")

        items = await _collect(log, "s1", "r1", after_id=1)
        assert [(item.id, item.event) for item in items] == [(2, "assistant.token")]
        assert items[0].output_id == "o1"
        assert items[0].to_json()["run_id"] == "r1"

        log.open("s1", "r2")
        log.channel("s1", "r2").publish("tool.started")
        log.seal("s1", "r2")
        assert [item.id for item in await _collect(log, "s1", "r2")] == [1]

    asyncio.run(scenario())


def test_subscriber_receives_live_events_heartbeats_and_ends_after_seal() -> None:
    async def scenario() -> None:
        log = RunLog()
        log.open("s1", "r1")
        channel = log.channel("s1", "r1")
        received: list = []

        async def follow() -> None:
            async for item in log.subscribe("s1", "r1", after_id=None, heartbeat_seconds=0.02):
                received.append(item)

        follower = asyncio.create_task(follow())
        await asyncio.sleep(0.05)
        channel.publish("tool.started")
        await asyncio.sleep(0)
        channel.publish("tool.completed")
        log.seal("s1", "r1")
        await asyncio.wait_for(follower, timeout=1)

        events = [item.event for item in received if isinstance(item, StreamEvent)]
        assert events == ["tool.started", "tool.completed"]
        assert any(item is HEARTBEAT for item in received)

    asyncio.run(scenario())


def test_sealed_or_replaced_runs_drop_late_events() -> None:
    async def scenario() -> None:
        log = RunLog()
        log.open("s1", "r1")
        old = log.channel("s1", "r1")
        log.seal("s1", "r1")
        old.publish("tool.started")
        assert await _collect(log, "s1", "r1") == []

        log.open("s1", "r2")
        old.publish("late.event")
        assert log.append("s1", "r1", kind="event", event="late") is None
        assert not log.has_run("s1", "r1")
        assert log.has_run("s1", "r2")

    asyncio.run(scenario())


def test_evicted_cursor_yields_stream_reset_then_continues() -> None:
    async def scenario() -> None:
        log = RunLog(max_events_per_run=10)
        log.open("s1", "r1")
        channel = log.channel("s1", "r1")
        for index in range(15):
            channel.publish("assistant.token", {"delta": str(index)})
        log.seal("s1", "r1")

        items = await _collect(log, "s1", "r1", after_id=2)
        assert items[0].event == "stream.reset"
        assert items[0].kind == "control"
        assert items[0].id == 5
        # The snapshot covers every evicted event up to the reset id.
        assert items[0].data == {"head_id": 15, "outputs": {"": "01234"}}
        assert [item.id for item in items[1:]] == list(range(6, 16))

    asyncio.run(scenario())


def test_stream_reset_snapshot_restores_outputs_across_eviction_and_replay_cap() -> None:
    async def scenario() -> None:
        log = RunLog(max_events_per_run=12)
        log.open("s1", "r1")
        channel = log.channel("s1", "r1")
        channel.publish("assistant.token", {"delta": "甲"}, output_id="o1")
        channel.publish("assistant.token", {"delta": "乙"}, output_id="o1")
        channel.publish("tool.started", {"tool": "db", "call_id": "c1"})
        channel.publish("tool.completed", {"tool": "db", "call_id": "c1"})
        for index in range(20):
            channel.publish("assistant.token", {"delta": str(index % 10)}, output_id="o2")
        channel.publish("assistant.completed", {"reply": "最终回复"}, output_id="o3")
        log.seal("s1", "r1")

        # Event ids: 1-2 o1 tokens, 3-4 tools, 5-24 o2 tokens, 25 o3 completion.
        # Eviction path: cursor below evicted_until (13); ids 1-13 are gone.
        evicted = await _collect(log, "s1", "r1", after_id=1)
        reset = evicted[0]
        assert reset.event == "stream.reset"
        assert reset.id == 13
        assert reset.data == {"head_id": 25, "outputs": {"o1": "甲乙", "o2": "012345678"}}
        assert [item.id for item in evicted[1:]] == list(range(14, 26))

        # Replay cap path: events are still retained, the backlog exceeds the cap.
        capped = []
        async for item in log.subscribe(
            "s1", "r1", after_id=None, heartbeat_seconds=0.05, max_replay_events=3
        ):
            capped.append(item)
        reset = capped[0]
        assert reset.event == "stream.reset"
        assert reset.id == 22
        assert reset.data["head_id"] == 25
        # Every output's full text up to the reset id is present (o3 ends later).
        assert reset.data["outputs"] == {
            "o1": "甲乙",
            "o2": "012345678901234567",
        }
        assert [item.id for item in capped[1:]] == [23, 24, 25]

    asyncio.run(scenario())


def test_drop_session_ends_subscription_and_only_sealed_books_are_evicted() -> None:
    async def scenario() -> None:
        log = RunLog(max_sessions=1)
        log.open("s1", "r1")
        log.open("s2", "r2")
        # s1 is still active, so it survives the session limit.
        assert log.has_run("s1", "r1")
        log.seal("s1", "r1")
        log.open("s3", "r3")
        assert not log.has_run("s1", "r1")

        follower = asyncio.create_task(_collect(log, "s2", "r2"))
        await asyncio.sleep(0.01)
        log.drop_session("s2")
        assert await asyncio.wait_for(follower, timeout=1) == []

    asyncio.run(scenario())


def test_events_outside_the_catalog_are_refused() -> None:
    async def scenario() -> None:
        log = RunLog()
        log.open("s1", "r1")
        channel = log.channel("s1", "r1")
        channel.publish("tool.progress")  # not in the catalog
        channel.publish("run.state")  # a control name is not a business event
        channel.publish(RunEvent.TOOL_STARTED)
        channel.publish("domain.coding.file_read", {"path": "a.py"})
        channel.publish("domain.Coding.bad")
        assert log.append("s1", "r1", kind="control", event="tool.started") is None
        assert log.append("s1", "r1", kind="control", event=ControlEvent.RUN_STATE) is not None
        log.seal("s1", "r1")

        items = await _collect(log, "s1", "r1")
        assert [(item.kind, item.event, item.data) for item in items] == [
            ("event", "tool.started", {}),
            ("event", "domain.coding.file_read", {"path": "a.py"}),
            ("control", "run.state", {}),
        ]

    asyncio.run(scenario())


def test_every_catalog_name_is_dotted_and_unique() -> None:
    names = [str(name) for name in (*RunEvent, *AppEvent, *ControlEvent)]
    assert len(names) == len(set(names))
    assert all("." in name for name in names)
    assert not any(name.startswith("domain.") for name in names)


def test_domain_namespace_is_accepted_as_business_events_only() -> None:
    assert is_known_event("event", "domain.arcade.route_ready")
    assert is_known_event("event", domain_event("coding", "file_read_2"))
    for name in ("domain.arcade", "domain.Arcade.x", "domain.arcade.x.y", "domain..x", "domains.arcade.x"):
        assert not is_known_event("event", name)
    assert not is_known_event("control", "domain.arcade.route_ready")
    for namespace, name in (("arcade", ""), ("Arcade", "x"), ("arcade.x", "y"), ("1x", "y")):
        with pytest.raises(ValueError):
            domain_event(namespace, name)
