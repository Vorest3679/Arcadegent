"""Unit tests for arcade domain memory, executors, and argument preparers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.agent.runtime.session_state import (
    AgentSessionState,
    get_working_memory_artifact,
    set_working_memory_artifact,
)
from app.agent.tools.registry import ToolExecutionResult
from app.agent.tools.spec import ToolContext
from app.domain.arcade import observations
from app.domain.arcade.domain import ArcadeTurnDomain
from app.domain.arcade.tools.db_query_tool import DBQueryTool
from app.domain.arcade.tools.executors import (
    db_query as db_query_executor,
    result_selection as result_selection_executor,
    summary as summary_executor,
)
from app.infra.db.local import LocalArcadeStore


def _domain() -> ArcadeTurnDomain:
    return ArcadeTurnDomain()


def _db_context(tmp_path: Path, rows: list[dict[str, Any]]) -> ToolContext:
    path = tmp_path / "shops.jsonl"
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    tool = DBQueryTool(LocalArcadeStore.from_jsonl(path))
    return ToolContext(lambda name: tool if name == "db_query_tool" else None)


def test_db_query_executor_lookup_city_normalization_and_sort_backfill(tmp_path: Path) -> None:
    rows = [
        {
            "source": "bemanicn",
            "id": 1,
            "name": "Alpha Arcade",
            "city_code": "110100000000",
            "city_name": "Beijing",
            "arcades": [{"title_name": "maimai DX", "quantity": 2}],
        },
        {
            "source": "bemanicn",
            "id": 2,
            "name": "Beta Arcade",
            "city_code": "310100000000",
            "city_name": "Shanghai",
            "arcades": [{"title_name": "maimai DX", "quantity": 5}],
        },
    ]
    context = _db_context(tmp_path, rows)

    single = db_query_executor.execute(context, {"shop_id": 1, "page": 1, "page_size": 1})
    assert single.output["shop"]["id"] == 1

    # A city name mistakenly passed in city_code is normalized to city_name.
    by_city = db_query_executor.execute(
        context, {"keyword": "maimai", "city_code": "Beijing", "has_arcades": True, "page": 1, "page_size": 10}
    )
    assert by_city.output["total"] == 1
    assert [row["id"] for row in by_city.output["shops"]] == [1]

    # sort_title_name is backfilled from keyword when sorting by title_quantity.
    sorted_res = db_query_executor.execute(
        context,
        {
            "keyword": "maimai",
            "has_arcades": True,
            "sort_by": "title_quantity",
            "sort_order": "desc",
            "sort_title_name": None,
            "page": 1,
            "page_size": 10,
        },
    )
    assert [row["id"] for row in sorted_res.output["shops"]] == [2, 1]
    assert sorted_res.output["query"]["sort_title_name"] == "maimai"


def test_result_selection_commits_ordered_candidates_and_rejects_invalid_ids() -> None:
    state = AgentSessionState(session_id="s_selection")
    set_working_memory_artifact(
        state.working_memory,
        "search_candidates",
        [{"id": 2, "name": "near"}, {"id": 1, "name": "far"}, {"id": 3, "name": "excluded"}],
        turn_index=1,
    )

    args, hydrated = result_selection_executor.prepare_arguments({"selected_shop_ids": [2, 1]}, state.working_memory)
    outcome = result_selection_executor.execute(None, args)  # type: ignore[arg-type]
    assert hydrated == ["selected_shops"]
    assert outcome.output["selected_shop_ids"] == [2, 1]
    assert [shop["id"] for shop in outcome.output["shops"]] == [2, 1]
    assert outcome.artifacts[0].key == "selected_shops"
    assert outcome.artifacts[0].display is True

    with pytest.raises(ValueError, match="current-turn candidates"):
        result_selection_executor.prepare_arguments({"selected_shop_ids": [99]}, state.working_memory)
    with pytest.raises(ValueError, match="duplicates"):
        result_selection_executor.prepare_arguments({"selected_shop_ids": [1, 1]}, state.working_memory)
    empty_args, _ = result_selection_executor.prepare_arguments({"selected_shop_ids": []}, state.working_memory)
    assert result_selection_executor.execute(None, empty_args).output["shops"] == []  # type: ignore[arg-type]


def test_explicit_selection_overrides_candidates_and_detail_for_display() -> None:
    domain = _domain()
    memory: dict[str, Any] = {}
    set_working_memory_artifact(memory, "shops", [{"id": 1}, {"id": 2}, {"id": 3}], turn_index=1)
    set_working_memory_artifact(memory, "shop", {"id": 3}, turn_index=1)
    set_working_memory_artifact(memory, "selected_shops", [{"id": 2}, {"id": 1}], turn_index=1)

    assert [row["id"] for row in domain.display_shops(memory)] == [2, 1]


@pytest.mark.parametrize(
    ("message", "artifact_key", "artifact_value", "expected_origin"),
    [
        (
            "附近最近的机厅",
            "client_location",
            {"lng": 116.397428, "lat": 39.90923, "accuracy_m": 20},
            (116.397428, 39.90923, "wgs84"),
        ),
        (
            "鲁迅公园附近的机厅",
            "resolved_locations",
            [{"name": "鲁迅公园", "location": "121.48819,31.27687"}],
            (121.48819, 31.27687, "gcj02"),
        ),
    ],
)
def test_db_query_preparer_hydrates_nearby_origin(
    message: str,
    artifact_key: str,
    artifact_value: Any,
    expected_origin: tuple[float, float, str],
) -> None:
    state = AgentSessionState(session_id="s_nearby")
    state.working_memory["last_request"] = {"message": message, "page_size": 5}
    set_working_memory_artifact(state.working_memory, artifact_key, artifact_value)

    args, hydrated = db_query_executor.prepare_arguments({"page": 1, "page_size": 5}, state.working_memory)

    assert (args["sort_by"], args["sort_order"]) == ("distance", "asc")
    assert (args["origin_lng"], args["origin_lat"], args["origin_coord_system"]) == expected_origin
    assert hydrated == ["sort_by", "sort_order", "origin_lng", "origin_lat", "origin_coord_system"]


@pytest.mark.parametrize("raw_args", [{"topic": "search"}, {"topic": "search", "sort_by": "default"}])
def test_summary_preparer_hydrates_search_and_sort_context(raw_args: dict[str, Any]) -> None:
    state = AgentSessionState(session_id="s_sum")
    set_working_memory_artifact(state.working_memory, "total", 5)
    set_working_memory_artifact(state.working_memory, "shops", [{"name": "A"}])
    state.working_memory["keyword"] = "maimai"
    state.working_memory["last_db_query"] = {
        "sort_by": "title_quantity",
        "sort_order": "desc",
        "sort_title_name": "maimai",
    }

    args, hydrated = summary_executor.prepare_arguments(raw_args, state.working_memory)

    assert (args["total"], args["keyword"]) == (5, "maimai")
    assert (args["sort_by"], args["sort_order"], args["sort_title_name"]) == ("title_quantity", "desc", "maimai")
    assert {"total", "shops", "keyword", "sort_by", "sort_order", "sort_title_name"} <= set(hydrated)


def test_summary_preparer_hydrates_navigation_context() -> None:
    state = AgentSessionState(session_id="s_nav")
    set_working_memory_artifact(state.working_memory, "route", {"provider": "amap", "mode": "walking"})
    set_working_memory_artifact(state.working_memory, "shops", [{"name": "Foo Arcade"}])

    args, hydrated = summary_executor.prepare_arguments({"topic": "navigation"}, state.working_memory)

    assert args["topic"] == "navigation"
    assert isinstance(args["route"], dict)
    assert args["shop_name"] == "Foo Arcade"
    assert hydrated == ["route", "shop_name"]


def test_build_worker_memory_snapshot_copies_promotable_artifacts() -> None:
    domain = _domain()
    state = AgentSessionState(session_id="s_snapshot")
    set_working_memory_artifact(state.working_memory, "shops", [{"name": "Alpha"}], turn_index=1)
    set_working_memory_artifact(state.working_memory, "route", {"provider": "amap", "mode": "walking"}, turn_index=1)
    state.working_memory["keyword"] = "maimai"
    state.working_memory["last_db_query"] = {"keyword": "maimai"}
    state.working_memory["last_route_endpoints"] = {
        "origin": {"lng": 116.3, "lat": 39.9},
        "destination": {"lng": 116.4, "lat": 39.91},
    }

    prepared = domain.prepare_turn_memory(state.working_memory)
    assert "route" not in prepared["artifacts"]

    worker_memory = domain.worker_memory_snapshot(prepared)
    assert get_working_memory_artifact(worker_memory, "shops")[0]["name"] == "Alpha"
    assert get_working_memory_artifact(worker_memory, "route") is None
    assert worker_memory["keyword"] == "maimai"
    assert worker_memory["last_db_query"]["keyword"] == "maimai"
    assert worker_memory["last_route_endpoints"] == state.working_memory["last_route_endpoints"]

    # Unchanged snapshot artifacts are not re-promoted as new turn results.
    assert domain.artifact_sink.promote(child_memory=worker_memory, parent_memory=state.working_memory, turn_index=2) == {}
    assert state.working_memory["artifact_meta"]["shops"]["turn_index"] == 1
    set_working_memory_artifact(worker_memory, "shops", [], turn_index=2)
    assert domain.artifact_sink.promote(child_memory=worker_memory, parent_memory=state.working_memory, turn_index=2) == {
        "shops": []
    }


def test_apply_tool_memory_keeps_mcp_resolved_locations() -> None:
    domain = _domain()
    state = AgentSessionState(session_id="s_mcp_geo")

    result = ToolExecutionResult(
        call_id="call_geo",
        tool_name="mcp__amap__maps_geo",
        status="completed",
        output={
            "server": "amap",
            "tool": "maps_geo",
            "data": {"locations": [{"name": "鲁迅公园", "lng": 121.48819, "lat": 31.27687}]},
        },
    )
    domain.artifact_sink.apply(state, domain.artifacts_from_result(state=state, result=result))
    observations.apply_tool_result(intent_policy=domain.intent_policy, state=state, result=result)

    assert get_working_memory_artifact(state.working_memory, "resolved_locations")[0]["name"] == "鲁迅公园"
    assert state.working_memory["last_mcp_result"]["tool"] == "maps_geo"


def test_worker_promotions_keep_last_mcp_result_and_rewritten_fields() -> None:
    domain = _domain()
    parent_memory = {"last_request": {"keyword": "maimai"}, "last_db_query": {"keyword": "maimai"}}
    worker_state = AgentSessionState(
        session_id="s_worker",
        working_memory=domain.worker_memory_snapshot(parent_memory),
    )
    worker_state.working_memory["last_mcp_result"] = {
        "server": "amap",
        "tool": "maps_geo",
        "data": {"locations": [{"name": "虹口足球场", "lng": 121.48, "lat": 31.27}]},
    }
    result = ToolExecutionResult(
        call_id="call_query",
        tool_name="db_query_tool",
        status="completed",
        output={"shops": [{"id": 1, "name": "Alpha"}], "query": {"keyword": "maimai"}},
    )

    observations.apply_tool_result(state=worker_state, result=result, intent_policy=domain.intent_policy)
    promotions = domain.worker_memory_promotions(worker_state.working_memory)

    assert promotions["last_mcp_result"]["tool"] == "maps_geo"
    # The worker really queried, so its value wins even when it matches the mount snapshot.
    assert promotions["last_db_query"] == {"keyword": "maimai"}
