"""MCP discovery and dispatch behavior for the tool registry."""

from pathlib import Path

import pytest

from backend.app.tests.unit.support._tool_registry_test_support import (
    _build_mcp_gateway,
    _build_registry,
    _run,
)

pytestmark = pytest.mark.requires_mcp


def test_tool_registry_includes_discovered_mcp_tools_when_allowed(tmp_path: Path) -> None:
    registry = _build_registry(tmp_path, mcp_tool_gateway=_build_mcp_gateway())

    definitions = _run(registry.tool_definitions(allowed_tools=["route_plan_tool", "mcp__*"]))
    names = [
        item["function"]["name"]
        for item in definitions
        if isinstance(item, dict) and isinstance(item.get("function"), dict)
    ]

    assert "route_plan_tool" in names
    assert "mcp__amap__maps_direction_walking" in names

def test_tool_registry_gettools_aggregates_plugin_and_mcp_tools(tmp_path: Path) -> None:
    registry = _build_registry(tmp_path, mcp_tool_gateway=_build_mcp_gateway())

    tools = _run(registry.gettools())
    arcade = {tool.name for tool in _run(registry.list_tools(provider="arcade"))}
    mcp = {tool.name for tool in _run(registry.list_tools(provider="mcp"))}

    assert "db_query_tool" in tools
    assert "result_selection_tool" in tools
    assert {"db_query_tool", "result_selection_tool"} <= arcade
    assert "mcp__amap__maps_direction_walking" in tools
    assert mcp == {"mcp__amap__maps_direction_walking"}

def test_tool_registry_can_execute_discovered_mcp_tool(tmp_path: Path) -> None:
    registry = _build_registry(tmp_path, mcp_tool_gateway=_build_mcp_gateway())

    result = _run(registry.execute(
        call_id="c6",
        tool_name="mcp__amap__maps_direction_walking",
        raw_arguments={
            "origin": "116.3,39.9",
            "destination": "116.4,39.91",
        },
        allowed_tools=["mcp__*"],
    ))

    assert result.status == "completed"
    assert result.output["server"] == "amap"
    assert result.output["tool"] == "maps_direction_walking"
    assert result.output["route"]["distance_m"] == 1234
    assert result.output["route"]["duration_s"] == 678
