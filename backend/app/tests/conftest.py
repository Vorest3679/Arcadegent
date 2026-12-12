"""Test fixtures shared by unit/integration tests."""

from __future__ import annotations

import importlib
import os
from functools import lru_cache

import pytest


@lru_cache(maxsize=1)
def _fastmcp_available() -> bool:
    try:
        importlib.import_module("fastmcp")
    except Exception:
        return False
    return True


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip MCP SDK tests when FastMCP is not installed unless CI requires it.

    MCP tests must stay importable without FastMCP, so import the SDK inside the
    test body (or via ``pytest.importorskip``) and mark the test with
    ``requires_mcp``. Without the marker a missing dependency surfaces as a
    collection error and aborts the whole suite.
    """
    del config
    if _fastmcp_available():
        return
    if os.getenv("ARCADEGENT_REQUIRE_MCP") == "1":
        raise pytest.UsageError(
            "ARCADEGENT_REQUIRE_MCP=1 but the fastmcp SDK is not installed"
        )
    skip_marker = pytest.mark.skip(reason="fastmcp SDK is not installed")
    for item in items:
        if item.get_closest_marker("requires_mcp"):
            item.add_marker(skip_marker)
