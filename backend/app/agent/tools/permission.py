"""Tool permission checks for runtime execution chain.

Effective access follows one unified rule across builtin, plugin and MCP tools:
``agent.allowed_tools`` minus any policy ``disabled_tools`` (exact names or
shell-style wildcards such as ``mcp__*``).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from fnmatch import fnmatchcase

_MCP_TOOL_PREFIX = "mcp__"
_MCP_TOOL_WILDCARD = "mcp__*"


class ToolPermissionError(RuntimeError):
    """Raised when a tool call violates the agent's allowed list or disabled policy."""


def is_tool_disabled(tool_name: str, disabled_tools: Iterable[str]) -> bool:
    """Return True when ``tool_name`` matches any exact name or wildcard in ``disabled_tools``."""
    return any(fnmatchcase(tool_name, pattern) for pattern in disabled_tools)


class ToolPermissionChecker:
    """Validate tool calls against ``allowed_tools`` and ``disabled_tools``."""

    def ensure_allowed(
        self,
        *,
        tool_name: str,
        allowed_tools: Sequence[str],
        disabled_tools: Iterable[str] = (),
    ) -> None:
        if is_tool_disabled(tool_name, disabled_tools):
            raise ToolPermissionError(f"tool_disabled:{tool_name}")
        if tool_name in allowed_tools:
            return
        if tool_name.startswith(_MCP_TOOL_PREFIX) and _MCP_TOOL_WILDCARD in allowed_tools:
            return
        raise ToolPermissionError(f"tool_not_allowed:{tool_name}")


__all__ = ["ToolPermissionChecker", "ToolPermissionError", "is_tool_disabled"]
