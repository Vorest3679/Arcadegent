"""Unit tests for arcade domain incremental context snapshot providers."""

from __future__ import annotations

from app.agent.context import ContextRenderer
from app.agent.runtime.session_state import AgentSessionState, set_working_memory_artifact
from app.agent.subagents.roster import AgentDefinition
from app.domain.arcade.context_providers import ArcadeContextProvider
from app.domain.arcade.domain import ArcadeTurnDomain
from app.protocol.messages import ChatRequest


def _agent(name: str = "main_agent", role: str = "entry") -> AgentDefinition:
    return AgentDefinition(name=name, prompt=f"{name}.md", allowed_tools=(), role=role)  # type: ignore[arg-type]


def test_arcade_provider_extracts_location_filters_shop_details_and_route() -> None:
    provider = ArcadeContextProvider()
    state = AgentSessionState(session_id="s_arcade")
    state.working_memory.update(
        {
            "shops": [
                {
                    "id": 1,
                    "name": "Alpha Arcade",
                    "city_name": "Shanghai",
                    "price": 1.5,
                    "start_time": 10,
                    "end_time": 24,
                    "transport": "Metro line 2",
                    "comment": "Late-night crowd",
                    "arcades": [
                        {
                            "title_name": "maimai DX",
                            "quantity": 4,
                            "coin": 4,
                            "comment": "well maintained",
                        }
                    ],
                }
            ],
            "route": {
                "provider": "amap",
                "mode": "walking",
                "distance_m": 900,
                "duration_s": 720,
                "hint": "Head north.",
            },
            "last_route_endpoints": {
                "origin": {"lng": 121.45, "lat": 31.22},
                "destination": {"lng": 121.47, "lat": 31.23},
            },
        }
    )
    request = ChatRequest(
        message="find maimai",
        province_code="310000000000",
        page_size=10,
        location={"lng": 121.473024, "lat": 31.228048, "accuracy_m": 25, "city": "上海市", "district": "黄浦区"},
    )

    snap = provider.snapshot(state=state, request=request, subagent=_agent(), trigger="tool_result")

    assert snap["client_location"]["lng"] == 121.473024
    assert snap["client_location"]["coord_system"] == "wgs84"
    assert snap["client_location"]["region"] == "上海市 / 黄浦区"
    assert snap["request_filters"] == {"province_code": "310000000000", "page_size": 10}
    detail = snap["shop_details"][0]
    assert detail["basic"]["name"] == "Alpha Arcade"
    assert detail["hours"]["hours_text"] == "10:00-次日00:00"
    assert detail["hours"]["open_overnight"] is True
    assert detail["pricing"]["token_price_text"] == "1.5 元/币"
    assert detail["transport"] == {"summary": "Metro line 2"}
    assert detail["comment"] == {"summary": "Late-night crowd"}
    assert detail["arcades"][0]["base_play_price_text"] == "6 元/局"
    assert snap["route"]["destination_name"] == "Alpha Arcade"
    assert snap["route"]["distance_m"] == 900
    assert snap["last_route_endpoints"]["origin"] == {"lng": 121.45, "lat": 31.22}


def test_arcade_provider_weekly_hours_and_selected_shops_precedence() -> None:
    provider = ArcadeContextProvider()
    state = AgentSessionState(session_id="s_weekly")
    set_working_memory_artifact(
        state.working_memory,
        "shops",
        [{"id": 1, "name": "Unselected"}],
    )
    set_working_memory_artifact(
        state.working_memory,
        "selected_shops",
        [
            {
                "id": 2,
                "name": "Selected Shop",
                "opening_hours": [
                    {"day": "mon", "open": "10:00", "close": "22:00"},
                    {"day": "tue", "open": "10:00", "close": "22:00"},
                    {"day": "wed", "open": "10:00", "close": "+1 01:00"},
                ],
            }
        ],
    )

    snap = provider.snapshot(
        state=state,
        request=ChatRequest(message="hours"),
        subagent=_agent(),
        trigger="tool_result",
    )
    assert len(snap["shop_details"]) == 1
    assert snap["shop_details"][0]["id"] == 2
    assert snap["shop_details"][0]["hours"]["hours_text"] == "周一至周二 10:00-22:00；周三 10:00-次日01:00"
    assert snap["shop_details"][0]["hours"]["open_overnight"] is True


def test_arcade_provider_worker_mount_forks_location_and_endpoints_without_stale_route() -> None:
    domain = ArcadeTurnDomain()
    renderer = ContextRenderer(snapshot_fn=domain.context_snapshot)
    parent = AgentSessionState(session_id="s_nav")
    set_working_memory_artifact(parent.working_memory, "client_location", {"lng": 121.47, "lat": 31.23})
    set_working_memory_artifact(parent.working_memory, "route", {"mode": "walking", "distance_m": 500})
    parent.working_memory["last_route_endpoints"] = {
        "origin": {"lng": 121.45, "lat": 31.22},
        "destination": {"lng": 121.47, "lat": 31.23},
    }
    renderer.capture_updates(
        state=parent,
        request=ChatRequest(message="switch mode"),
        subagent=_agent("main_agent", "entry"),
        scope="conversation",
        trigger="user_turn",
    )

    worker = AgentSessionState(session_id="s_nav")
    set_working_memory_artifact(worker.working_memory, "client_location", {"lng": 121.47, "lat": 31.23})
    worker.working_memory["last_route_endpoints"] = dict(parent.working_memory["last_route_endpoints"])

    forked = renderer.fork_for_worker(
        parent_state=parent,
        worker_state=worker,
        request=ChatRequest(message="switch mode"),
        worker_subagent=_agent("navigation_worker", "worker"),
    )
    joined = "\n".join(forked)
    assert "runtime_state.client_location has updated:" in joined
    assert "runtime_state.last_route_endpoints has updated:" in joined
    assert "runtime_state.route has updated:" not in joined


def test_arcade_provider_skips_duplicate_shop_details_on_search_worker_tool_result() -> None:
    provider = ArcadeContextProvider()
    state = AgentSessionState(session_id="s_sw")
    set_working_memory_artifact(state.working_memory, "shops", [{"id": 1, "name": "Alpha", "price": 1.0}])

    worker_snap = provider.snapshot(
        state=state,
        request=ChatRequest(message="find"),
        subagent=_agent("search_worker", "worker"),
        trigger="tool_result",
    )
    main_snap = provider.snapshot(
        state=state,
        request=ChatRequest(message="find"),
        subagent=_agent("main_agent", "entry"),
        trigger="tool_result",
    )
    assert "shop_details" not in worker_snap
    assert main_snap["shop_details"][0]["basic"]["name"] == "Alpha"


def test_db_query_and_result_selection_slim_model_output_while_keeping_full_artifacts() -> None:
    from app.agent.tools.spec import ToolContext
    from app.domain.arcade.tools.executors import db_query as db_query_exec
    from app.domain.arcade.tools.executors import result_selection as result_selection_exec

    raw_row = {
        "id": 42,
        "name": "Gamma Arcade",
        "city_name": "Shanghai",
        "address": "Test Rd 1",
        "url": "https://arcade.example/42",
        "type": "mall",
        "status": 1,
        "pay_type": "qr",
        "ea_status": 1,
        "coord_system": "gcj02",
        "price": 1.0,
        "arcades": [
            {"id": 900 + i, "title_id": i, "title_name": f"Title {i}", "quantity": 2, "comment": None}
            for i in range(18)
        ],
        "raw": {"huge": "x" * 2000},
        "_search_blob": "gamma arcade " + "y" * 800,
        "_load_line": 7,
        "image_thumb": {"url": "https://img.invalid/1.jpg"},
        "option1": None,
        "country_code": None,
    }

    class _FakeDB:
        def search_shops(self, **kwargs):
            _ = kwargs
            return [raw_row], 1

    outcome = db_query_exec.execute(
        ToolContext(lambda name: _FakeDB() if name == "db_query_tool" else None),
        {"page": 1, "page_size": 5, "keyword": "Gamma"},
    )
    projected = outcome.output["shops"][0]
    assert projected["id"] == 42
    assert projected["name"] == "Gamma Arcade"
    assert projected["address"] == "Test Rd 1"
    assert projected["price"] == 1.0
    # Status/URL/coordinate-system metadata is no longer in the compact list
    # projection; single-shop lookups are the path for those fields.
    for dropped in ("url", "pay_type", "type", "status", "ea_status", "coord_system"):
        assert dropped not in projected
    assert len(projected["arcades"]) == 16
    assert projected["arcades"][0] == {"title_name": "Title 0", "quantity": 2}
    assert projected["arcades_truncated"] is True
    assert projected["arcades_total"] == 18
    for junk in ("raw", "_search_blob", "_load_line", "image_thumb", "option1", "country_code"):
        assert junk not in projected
    # Full raw row stays intact in artifacts for UI/map/result_selection.
    shops_artifact = next(art for art in outcome.artifacts if art.key == "shops")
    assert shops_artifact.value[0]["raw"] == raw_row["raw"]

    sel_outcome = result_selection_exec.execute(
        ToolContext(lambda _: None),
        {"selected_shop_ids": [42], "selected_shops": [raw_row]},
    )
    assert sel_outcome.output["shops"] == [{"id": 42, "name": "Gamma Arcade", "city_name": "Shanghai"}]
    sel_artifact = next(art for art in sel_outcome.artifacts if art.key == "selected_shops")
    assert sel_artifact.value[0]["raw"] == raw_row["raw"]


def test_arcade_provider_empty_selected_shops_is_authoritative_and_preserves_gcj02_location() -> None:
    provider = ArcadeContextProvider()
    state = AgentSessionState(session_id="s_empty_sel")
    set_working_memory_artifact(state.working_memory, "shops", [{"id": 1, "name": "Old Shop"}])
    set_working_memory_artifact(state.working_memory, "selected_shops", [])
    set_working_memory_artifact(
        state.working_memory,
        "client_location",
        {"lng": 121.473, "lat": 31.228, "coord_system": "gcj02"},
    )

    snap = provider.snapshot(
        state=state,
        request=ChatRequest(message="clear"),
        subagent=_agent("main_agent", "entry"),
        trigger="tool_result",
    )
    assert "shop_details" not in snap
    assert snap["client_location"]["coord_system"] == "gcj02"


def test_arcade_worker_mount_does_not_leak_route_when_only_parent_route_exists() -> None:
    domain = ArcadeTurnDomain()
    renderer = ContextRenderer(snapshot_fn=domain.context_snapshot)
    parent = AgentSessionState(session_id="s_route_only")
    set_working_memory_artifact(parent.working_memory, "route", {"mode": "walking", "distance_m": 600})
    renderer.capture_updates(
        state=parent,
        request=ChatRequest(message="go"),
        subagent=_agent("main_agent", "entry"),
        scope="conversation",
        trigger="tool_result",
    )
    worker = AgentSessionState(session_id="s_route_only")
    forked = renderer.fork_for_worker(
        parent_state=parent,
        worker_state=worker,
        request=ChatRequest(message="go again"),
        worker_subagent=_agent("navigation_worker", "worker"),
    )
    assert forked == []


def test_shop_details_and_worker_envelope_preserve_extended_shop_metadata() -> None:
    from app.domain.arcade import worker_results

    row = {
        "id": 99,
        "name": "Meta Arcade",
        "city_name": "Shanghai",
        "url": "https://meta.example/99",
        "type": "mall",
        "status": 1,
        "pay_type": "qr",
        "ea_status": 1,
        "coord_system": "gcj02",
    }
    state = AgentSessionState(session_id="s_meta")
    set_working_memory_artifact(state.working_memory, "selected_shops", [row])

    snap = ArcadeContextProvider().snapshot(
        state=state,
        request=ChatRequest(message="status"),
        subagent=_agent("main_agent", "entry"),
        trigger="tool_result",
    )
    basic = snap["shop_details"][0]["basic"]
    for key in ("url", "type", "status", "pay_type", "ea_status", "coord_system"):
        assert basic[key] == row[key]

    envelope = worker_results.build_worker_envelope(
        worker_name="search_worker",
        run_id="wrk_1",
        task="find",
        worker_memory=state.working_memory,
        final_text="done",
        promoted_artifacts={"shops": [row], "selected_shops": [row], "total": 1},
        failed_error=None,
    )
    brief = envelope["result"]["shops"][0]
    for key in ("url", "type", "status", "pay_type", "ea_status", "coord_system"):
        assert brief[key] == row[key]
