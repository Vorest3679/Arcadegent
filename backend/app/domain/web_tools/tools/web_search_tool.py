"""``web_search`` tool spec and executor backed by ``WebSearchClientProtocol``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agent.tools.spec import ToolContext, ToolSpec
from app.domain.web_tools.tools.search_client import (
    WebSearchClientProtocol,
    WebSearchError,
)

_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "web_search.json"


async def execute(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    client: WebSearchClientProtocol | None = ctx.get("web_search_client")
    if client is None or not client.enabled:
        return {
            "status": "unavailable",
            "message": "网页搜索服务未配置，请联系管理员。",
        }
    try:
        result = await client.search(
            args.get("query"),
            count=args.get("count"),
            ori_question=args.get("ori_question"),
        )
    except WebSearchError as exc:
        return {
            "status": "error",
            "error": exc.code,
            "message": exc.message,
        }
    return {
        "status": "ok",
        "query": result.query,
        "result_count": len(result.results),
        "results": [item.to_dict() for item in result.results],
    }


def web_search_tool_spec() -> ToolSpec:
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


__all__ = ["execute", "web_search_tool_spec"]
