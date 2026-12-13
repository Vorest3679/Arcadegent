"""Validation and schema behavior for the tool registry."""

from __future__ import annotations

import asyncio

from app.agent.tools.local import LocalToolProvider
from app.agent.tools.permission import ToolPermissionChecker
from app.agent.tools.registry import ToolRegistry, _is_strict_compatible
from app.agent.tools.spec import ToolContext, ToolSpec


def _stub_executor(_context: ToolContext, args: dict) -> dict:
    return args


def _loose_registry() -> ToolRegistry:
    spec = ToolSpec(
        name="sample_tool",
        description="Sample tool with loose schema.",
        input_schema={
            "type": "object",
            "properties": {
                "origin": {
                    "type": "object",
                    "properties": {"lng": {"type": "number"}, "lat": {"type": "number"}},
                    "required": ["lng", "lat"],
                },
                "note": {"type": "string"},
            },
            "required": ["origin"],
        },
        executor=_stub_executor,
    )
    return ToolRegistry(
        local_provider=LocalToolProvider(specs=[spec]),
        permission_checker=ToolPermissionChecker(),
        strict_schema=True,
    )


def test_strict_compatibility_check_requires_closed_objects() -> None:
    assert _is_strict_compatible(
        {
            "type": "object",
            "properties": {"a": {"type": "string"}},
            "required": ["a"],
            "additionalProperties": False,
        }
    )
    # Missing properties in required -> not strict compatible.
    assert not _is_strict_compatible(
        {
            "type": "object",
            "properties": {"a": {"type": "string"}},
            "required": [],
            "additionalProperties": False,
        }
    )
    # Open additionalProperties -> not strict compatible.
    assert not _is_strict_compatible(
        {
            "type": "object",
            "properties": {"a": {"type": "string"}},
            "required": ["a"],
        }
    )
    # Nested objects must also be closed.
    assert not _is_strict_compatible(
        {
            "type": "object",
            "properties": {
                "a": {
                    "type": "object",
                    "properties": {"b": {"type": "string"}},
                    "required": ["b"],
                }
            },
            "required": ["a"],
            "additionalProperties": False,
        }
    )


def test_tool_definitions_do_not_claim_strict_for_loose_schema() -> None:
    registry = _loose_registry()
    definitions = asyncio.run(registry.tool_definitions(allowed_tools=["sample_tool"]))

    assert len(definitions) == 1
    function = definitions[0]["function"]
    assert function["strict"] is False
    assert set(function["parameters"]["properties"]) == {"origin", "note"}


def test_tool_registry_returns_validation_error_for_bad_args() -> None:
    registry = _loose_registry()
    result = asyncio.run(
        registry.execute(
            call_id="c1",
            tool_name="sample_tool",
            raw_arguments={"origin": {"lng": 116.3}},
            allowed_tools=["sample_tool"],
        )
    )
    assert result.status == "failed"
    assert result.output["error"]["type"] == "validation_error"
