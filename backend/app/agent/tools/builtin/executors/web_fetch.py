"""Executor for the manifest-registered ``web_fetch`` tool."""

from __future__ import annotations

from typing import Any

from app.agent.tools.builtin.web_fetch_client import WebFetchError, redact_url
from app.agent.tools.spec import ToolContext

_UNAVAILABLE_MESSAGE = "网页抓取服务未配置，请联系管理员。"


async def web_fetch(context: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """Fetch one http(s) page and return its title and Markdown body."""
    client = context.get("web_fetch_client")
    if client is None or not getattr(client, "enabled", False):
        return {"status": "unavailable", "message": _UNAVAILABLE_MESSAGE}
    url = args.get("url")
    try:
        result = await client.fetch(url if isinstance(url, str) else "")
    except WebFetchError as exc:
        return {"status": "error", "error": exc.code, "message": exc.message}
    return {
        "status": "ok",
        "url": redact_url(url if isinstance(url, str) else ""),
        "title": result.title,
        "content": result.content,
        "truncated": result.truncated,
    }
