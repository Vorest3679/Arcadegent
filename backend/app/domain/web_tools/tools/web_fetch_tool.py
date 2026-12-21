"""``web_fetch`` tool spec and executor backed by ``WebFetchClientProtocol``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agent.tools.spec import ToolContext, ToolSpec
from app.domain.web_tools.tools.client import (
    WebFetchClientProtocol,
    WebFetchError,
    redact_url,
)

_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "web_fetch.json"


async def execute(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    client: WebFetchClientProtocol | None = ctx.get("web_fetch_client")
    if client is None or not client.enabled:
        return {
            "status": "unavailable",
            "message": "网页抓取服务未配置，请联系管理员。",
        }
    url = args.get("url")
    try:
        result = await client.fetch(url)
    except WebFetchError as exc:
        return {
            "status": "error",
            "error": exc.code,
            "message": exc.message,
        }
    return {
        "status": "ok",
        "url": redact_url(url, include_path=True) if isinstance(url, str) else "",
        "title": result.title,
        "content": result.content,
        "truncated": result.truncated,
    }


def web_fetch_tool_spec() -> ToolSpec:
    raw = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    return ToolSpec(
        name=raw["name"],
        description=raw["description"],
        input_schema=raw["input_schema"],
        executor=execute,
        capabilities=tuple(raw.get("capabilities", ())),
        execution_mode=raw.get("execution_mode", "exclusive"),
        kind=raw.get("kind", "function"),
    )


__all__ = ["execute", "web_fetch_tool_spec"]
