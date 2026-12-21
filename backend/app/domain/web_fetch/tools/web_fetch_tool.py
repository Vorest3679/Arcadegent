"""Executor and ToolSpec builder for the ``web_fetch`` plugin tool."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.agent.tools.spec import ToolContext, ToolSpec
from app.domain.web_fetch.tools.client import (
    WebFetchClientProtocol,
    WebFetchError,
    redact_url,
)

SCHEMA_PATH = Path(__file__).resolve().with_name("schemas") / "web_fetch.json"
_UNAVAILABLE_MESSAGE = "网页抓取服务未配置，请联系管理员。"


async def execute(context: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """Fetch one http(s) page and return its title and Markdown body."""
    client: WebFetchClientProtocol | None = context.get("web_fetch_client")
    if client is None or not client.enabled:
        return {"status": "unavailable", "message": _UNAVAILABLE_MESSAGE}
    raw_url = args.get("url")
    url = raw_url if isinstance(raw_url, str) else ""
    try:
        result = await client.fetch(url)
    except WebFetchError as exc:
        return {"status": "error", "error": exc.code, "message": exc.message}
    return {
        "status": "ok",
        "url": redact_url(url, include_path=True),
        "title": result.title,
        "content": result.content,
        "truncated": result.truncated,
    }


def web_fetch_tool_spec() -> ToolSpec:
    """Validated ``web_fetch`` tool spec loaded from ``schemas/web_fetch.json``."""
    return ToolSpec.from_definition(SCHEMA_PATH, executor=execute)


__all__ = ["SCHEMA_PATH", "execute", "web_fetch_tool_spec"]
