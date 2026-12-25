"""Unit tests for RunScopedSessionStore and client snapshot validation."""

from __future__ import annotations

import pytest

from app.agent.runtime.session_state import AgentSessionState, AgentTurn
from app.infra.db.local.run_scoped_session_store import RunScopedSessionStore
from app.protocol.client_session import (
    ClientSessionStateSnapshot,
    ClientSessionTurnSnapshot,
    SnapshotValidationError,
    validate_snapshot_limits,
)
from app.protocol.messages import ChatSessionDetailDto, ChatSessionSummaryDto


def _make_detail(session_id: str, reply: str = "ok") -> ChatSessionDetailDto:
    return ChatSessionDetailDto(
        session_id=session_id,
        intent="search",
        active_subagent="main_agent",
        status="completed",
        reply=reply,
        turn_count=2,
        created_at="2026-12-25T00:00:00Z",
        updated_at="2026-12-25T00:00:01Z",
    )


def _make_summary(session_id: str, title: str = "hello") -> ChatSessionSummaryDto:
    return ChatSessionSummaryDto(
        session_id=session_id,
        title=title,
        preview="ok",
        intent="search",
        status="completed",
        turn_count=2,
        created_at="2026-12-25T00:00:00Z",
        updated_at="2026-12-25T00:00:01Z",
    )


def test_run_scoped_store_lifecycle_ownership_and_ack() -> None:
    now = 100.0
    store = RunScopedSessionStore(
        checkpoint_ttl_seconds=60.0,
        checkpoint_max_bytes=1024 * 1024,
        clock=lambda: now,
    )

    state = AgentSessionState(
        session_id="s_run1",
        client_id="owner-a",
        status="completed",
        turns=[AgentTurn(role="user", content="hi"), AgentTurn(role="assistant", content="ok")],
    )
    store.seed_run(state, run_id="r_1")
    assert store.verify_run_owner("s_run1", "r_1", client_id="owner-a") is True
    assert store.verify_run_owner("s_run1", "r_1", client_id="owner-b") is False
    assert store.health()["active_runs"] == 1

    cp = store.finish_run(
        "s_run1",
        run_id="r_1",
        client_id="owner-a",
        revision=1,
        detail=_make_detail("s_run1"),
        summary=_make_summary("s_run1"),
    )
    assert cp is not None
    assert cp.revision == 1
    # Server-side client_id is stripped from portable state.
    assert cp.state["client_id"] is None
    assert store.get_session_unscoped("s_run1") is None
    assert store.health()["active_runs"] == 0
    assert store.health()["checkpoint_count"] == 1
    assert store.health()["checkpoint_bytes"] > 0

    # Owner can read and verify SSE ownership for r_1 only; foreign client cannot.
    assert store.get_checkpoint("s_run1", "r_1", client_id="owner-a") is not None
    assert store.get_checkpoint("s_run1", "r_1", client_id="owner-b") is None
    assert store.verify_run_owner("s_run1", "r_1", client_id="owner-a") is True
    assert store.verify_run_owner("s_run1", "r_1", client_id="owner-b") is False
    assert store.verify_run_owner("s_run1", "r_other", client_id="owner-a") is False

    # Cross-client, same session_id, different run_id isolation (P0-2).
    other_state = AgentSessionState(session_id="s_run1", client_id="owner-b", status="running")
    store.seed_run(other_state, run_id="r_2")
    assert store.verify_run_owner("s_run1", "r_2", client_id="owner-a") is False
    assert store.verify_run_owner("s_run1", "r_2", client_id="owner-b") is True
    assert store.verify_run_owner("s_run1", "r_1", client_id="owner-b") is False
    store.discard_active("s_run1", run_id="r_2")

    # Foreign ack fails; owner ack deletes and reclaims bytes.
    assert store.ack_checkpoint("s_run1", "r_1", client_id="owner-b") is False
    assert store.ack_checkpoint("s_run1", "r_1", client_id="owner-a") is True
    assert store.get_checkpoint("s_run1", "r_1", client_id="owner-a") is None
    assert store.health()["checkpoint_count"] == 0
    assert store.health()["checkpoint_bytes"] == 0


def test_run_scoped_store_ttl_eviction_callbacks_and_single_entry_cap() -> None:
    now = 10.0
    removed_events: list[tuple[str, str]] = []
    store = RunScopedSessionStore(
        checkpoint_ttl_seconds=30.0,
        checkpoint_max_bytes=2048,
        clock=lambda: now,
        on_checkpoint_removed=lambda sid, rid: removed_events.append((sid, rid)),
    )

    for idx in range(1, 4):
        sid = f"s_evict_{idx}"
        state = AgentSessionState(
            session_id=sid,
            client_id="owner-a",
            status="completed",
            turns=[AgentTurn(role="user", content="x" * 200)],
        )
        store.seed_run(state, run_id=f"r_{idx}")
        cp = store.finish_run(
            sid,
            run_id=f"r_{idx}",
            client_id="owner-a",
            revision=1,
            detail=_make_detail(sid, reply="y" * 100),
            summary=_make_summary(sid),
        )
        assert cp is not None

    # Oldest checkpoint was evicted to stay within max_bytes and triggered callback.
    assert store.get_checkpoint("s_evict_1", "r_1", client_id="owner-a") is None
    assert ("s_evict_1", "r_1") in removed_events
    assert store.get_checkpoint("s_evict_3", "r_3", client_id="owner-a") is not None
    assert store.health()["checkpoint_bytes"] <= 2048

    # Oversized single checkpoint (> max_bytes) is rejected without evicting healthy ones (P1-3).
    huge_state = AgentSessionState(
        session_id="s_huge",
        client_id="owner-a",
        status="completed",
        turns=[AgentTurn(role="user", content="z" * 12000)],
    )
    store.seed_run(huge_state, run_id="r_huge")
    dropped = store.finish_run(
        "s_huge",
        run_id="r_huge",
        client_id="owner-a",
        revision=1,
        detail=_make_detail("s_huge", reply="z" * 2000),
        summary=_make_summary("s_huge"),
    )
    assert dropped is None
    assert ("s_huge", "r_huge") in removed_events
    assert store.get_checkpoint("s_evict_3", "r_3", client_id="owner-a") is not None
    assert store.health()["checkpoint_bytes"] <= 2048

    # Advance past TTL -> remaining checkpoint expires and notifies callback.
    now += 31.0
    assert store.get_checkpoint("s_evict_3", "r_3", client_id="owner-a") is None
    assert ("s_evict_3", "r_3") in removed_events
    assert store.health()["checkpoint_count"] == 0
    assert store.health()["checkpoint_bytes"] == 0


def test_snapshot_validation_limits_and_client_id_override() -> None:
    snapshot = ClientSessionStateSnapshot(
        session_id="s_snap01",
        client_id="spoofed-client",
        turns=[
            ClientSessionTurnSnapshot(
                role="user",
                content="hello",
                created_at="2026-12-25T00:00:00Z",
            ),
            ClientSessionTurnSnapshot(
                role="assistant",
                content="world",
                created_at="2026-12-25T00:00:01Z",
            ),
        ],
        created_at="2026-12-25T00:00:00Z",
        updated_at="2026-12-25T00:00:01Z",
    )

    size_bytes = validate_snapshot_limits(
        snapshot,
        expected_session_id="s_snap01",
        max_bytes=1024 * 1024,
        max_turns=10,
    )
    assert size_bytes > 0

    state = snapshot.to_agent_state(client_id="real-cookie-owner")
    assert state.client_id == "real-cookie-owner"

    with pytest.raises(SnapshotValidationError) as mismatch:
        validate_snapshot_limits(
            snapshot, expected_session_id="s_other", max_bytes=1024 * 1024, max_turns=10
        )
    assert mismatch.value.status_code == 422

    with pytest.raises(SnapshotValidationError) as too_many:
        validate_snapshot_limits(
            snapshot, expected_session_id="s_snap01", max_bytes=1024 * 1024, max_turns=1
        )
    assert too_many.value.status_code == 422

    with pytest.raises(SnapshotValidationError) as too_large:
        validate_snapshot_limits(
            snapshot, expected_session_id="s_snap01", max_bytes=64, max_turns=10
        )
    assert too_large.value.status_code == 413
