"""Test fixtures shared by unit/integration tests."""

from __future__ import annotations

import importlib
import os
import shutil
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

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


@pytest.fixture
def tmp_path() -> Path:
    """Workspace-local tmp path to avoid host temp directory permission issues."""
    base = Path("g:/coding/pytesttmp/arcadegent_agent_tests")
    base.mkdir(parents=True, exist_ok=True)
    case_dir = base / f"case_{uuid4().hex[:10]}"
    case_dir.mkdir(parents=True, exist_ok=True)
    try:
        yield case_dir
    finally:
        shutil.rmtree(case_dir, ignore_errors=True)
