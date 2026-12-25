"""Integration tests for GET /api/chat/sessions/{session_id}/export."""

from __future__ import annotations

import json
from pathlib import Path

from app.agent.runtime.session_state import AgentSessionState, AgentTurn
from backend.app.tests.integration.support._api_test_support import (
    InMemorySessionStateRepository,
    _authenticate_client,
    _build_client,
)

COMPACTION_PROMPT_TEXT = "【系统记忆压缩指令】这是只应留在服务端的压缩 prompt"
COMPACTION_SUMMARY_TEXT = "这是隐藏的压缩摘要正文"


def _seeded_store() -> InMemorySessionStateRepository:
    store = InMemorySessionStateRepository()
    store.seed(
        AgentSessionState(
            session_id="s_export000001",
            client_id="export-owner",
            status="completed",
            intent="search",
            active_subagent="main_agent",
            turns=[
                AgentTurn(role="user", content="帮我找北京的机厅"),
                AgentTurn(
                    role="assistant",
                    content="我先查一下。",
                    agent="main_agent",
                    scope="conversation",
                    payload={"model": {"tool_calls": [{"name": "db_query_tool"}]}},
                ),
                AgentTurn(
                    role="tool",
                    name="db_query_tool",
                    call_id="call_1",
                    agent="search_worker",
                    content=json.dumps({"hidden_tool_output": "TOOL_OUTPUT_MARKER"}, ensure_ascii=False),
                    payload={"status": "completed"},
                ),
                AgentTurn(
                    role="user",
                    content=COMPACTION_PROMPT_TEXT,
                    payload={"compaction": {"id": "cmp_1", "status": "completed"}},
                ),
                AgentTurn(
                    role="assistant",
                    content=COMPACTION_SUMMARY_TEXT,
                    payload={"compaction": {"id": "cmp_1", "status": "completed"}},
                ),
                AgentTurn(
                    role="assistant",
                    content="找到了 Gamma Arcade。",
                    scope="conversation",
                    payload={"final": True},
                ),
            ],
            working_memory={
                "reply": "找到了 Gamma Arcade。",
                "reply_secret": "WORKING_MEMORY_MARKER",
                "worker_runs": [{"note": "WORKER_RUN_MARKER"}],
                "usage_totals": {
                    "calls": 3,
                    "input_tokens": 10000,
                    "output_tokens": 2345,
                    "cached_input_tokens": 6250,
                    "reasoning_tokens": 800,
                    "usage_missing": 0,
                },
            },
        )
    )
    return store


def test_export_requires_valid_cookie(tmp_path: Path) -> None:
    store = _seeded_store()
    client = _build_client(tmp_path, session_store=store, authenticate_as=None)

    response = client.get("/api/chat/sessions/s_export000001/export")

    assert response.status_code == 401
    assert client.get(
        "/api/chat/sessions/s_export000001/export",
        params={"client_id": "export-owner"},
    ).status_code == 401


def test_export_hides_foreign_and_missing_sessions(tmp_path: Path) -> None:
    store = _seeded_store()
    client = _build_client(tmp_path, session_store=store)
    _authenticate_client(client, "other-client")

    assert client.get("/api/chat/sessions/s_export000001/export").status_code == 404
    assert client.get("/api/chat/sessions/s_export000001/export", params={"format": "markdown"}).status_code == 404
    assert client.get("/api/chat/sessions/s_missing000001/export").status_code == 404


def test_export_json_returns_attachment_with_projected_session(tmp_path: Path) -> None:
    store = _seeded_store()
    client = _build_client(tmp_path, session_store=store)
    _authenticate_client(client, "export-owner")

    response = client.get("/api/chat/sessions/s_export000001/export")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="arcadegent-session-s_export000001.json"'
    )
    payload = response.json()
    assert payload["format_version"] == 1
    assert isinstance(payload["exported_at"], str) and payload["exported_at"]
    assert payload["title"] == "帮我找北京的机厅"
    assert payload["usage"] == {
        "calls": 3,
        "input_tokens": 10000,
        "output_tokens": 2345,
        "cached_input_tokens": 6250,
        "reasoning_tokens": 800,
        "total_tokens": 12345,
        "cache_hit_rate": 0.625,
    }
    session = payload["session"]
    assert session["session_id"] == "s_export000001"
    assert session["status"] == "completed"
    assert session["intent"] == "search"
    assert session["active_subagent"] == "main_agent"
    assert [turn["role"] for turn in session["turns"]] == ["user", "assistant"]
    assert [turn["content"] for turn in session["turns"]] == [
        "帮我找北京的机厅",
        "找到了 Gamma Arcade。",
    ]
    assert session["turn_count"] == 2

    raw = json.dumps(payload, ensure_ascii=False)
    for forbidden in (
        COMPACTION_PROMPT_TEXT,
        COMPACTION_SUMMARY_TEXT,
        "cmp_1",
        "compaction",
        "TOOL_OUTPUT_MARKER",
        "WORKING_MEMORY_MARKER",
        "WORKER_RUN_MARKER",
        "client_id",
        "export-owner",
        "working_memory",
    ):
        assert forbidden not in raw, forbidden


def test_export_markdown_includes_roles_steps_and_filename(tmp_path: Path) -> None:
    store = _seeded_store()
    client = _build_client(tmp_path, session_store=store)
    _authenticate_client(client, "export-owner")

    response = client.get(
        "/api/chat/sessions/s_export000001/export",
        params={"format": "markdown"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/markdown; charset=utf-8"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="arcadegent-session-s_export000001.md"'
    )
    text = response.text
    assert text.startswith("# 帮我找北京的机厅")
    assert "s_export000001" in text
    assert "- LLM calls: 3" in text
    assert "- Tokens: 12,345 total (10,000 input / 2,345 output / 800 reasoning)" in text
    assert "- Cache hit rate: 62.5% (6,250 / 10,000 cached input tokens)" in text
    assert "completed" in text
    assert "search" in text
    assert "main_agent" in text
    assert "## User" in text
    assert "帮我找北京的机厅" in text
    assert "## Assistant" in text
    assert "找到了 Gamma Arcade。" in text
    assert "### Steps" in text
    assert "`db_query_tool`" in text
    assert "completed (agent: search_worker)" in text
    assert "我先查一下。" in text
    assert "agent: main_agent" in text
    for forbidden in (
        COMPACTION_PROMPT_TEXT,
        COMPACTION_SUMMARY_TEXT,
        "TOOL_OUTPUT_MARKER",
        "WORKING_MEMORY_MARKER",
        "WORKER_RUN_MARKER",
        "export-owner",
    ):
        assert forbidden not in text, forbidden


def test_export_rejects_unknown_format(tmp_path: Path) -> None:
    store = _seeded_store()
    client = _build_client(tmp_path, session_store=store)
    _authenticate_client(client, "export-owner")

    assert client.get(
        "/api/chat/sessions/s_export000001/export", params={"format": "pdf"}
    ).status_code == 422
