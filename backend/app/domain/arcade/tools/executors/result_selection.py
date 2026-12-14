"""Commit a bounded, ordered set of search results for UI presentation."""

from __future__ import annotations

from typing import Any

from app.agent.artifacts.model import Artifact
from app.agent.tools.base import ToolArgumentPreparationError, ToolOutcome
from app.agent.tools.spec import ToolContext


def _artifact(memory: dict[str, Any], key: str) -> Any:
    artifacts = memory.get("artifacts")
    return artifacts.get(key) if isinstance(artifacts, dict) and key in artifacts else memory.get(key)


def prepare_arguments(raw_arguments: dict[str, Any], runtime_context: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Resolve IDs only from results retrieved during this turn.

    The model may choose and order IDs, but it cannot manufacture shop payloads or
    resurrect a candidate from a previous turn.
    """
    args = dict(raw_arguments)
    ids = args.get("selected_shop_ids")
    if not isinstance(ids, list) or any(type(item) is not int for item in ids):
        raise ToolArgumentPreparationError("selected_shop_ids must be an array of integers")
    if len(ids) != len(set(ids)):
        raise ToolArgumentPreparationError("selected_shop_ids must not contain duplicates")
    candidates = _artifact(runtime_context, "search_candidates")
    if not isinstance(candidates, list):
        raise ToolArgumentPreparationError(
            "no current-turn search candidates are available; "
            "run db_query_tool in this turn before result_selection_tool"
        )
    by_id: dict[int, dict[str, Any]] = {}
    for item in candidates:
        if not isinstance(item, dict):
            continue
        shop_id = item.get("id")
        if type(shop_id) is int:
            by_id.setdefault(shop_id, item)
    unknown = [shop_id for shop_id in ids if shop_id not in by_id]
    if unknown:
        raise ToolArgumentPreparationError(
            "selected_shop_ids are not current-turn candidates: "
            f"{unknown}; select ids returned by this turn's db_query_tool"
        )
    args["selected_shops"] = [by_id[shop_id] for shop_id in ids]
    return args, ["selected_shops"]


_BRIEF_FIELDS = ("id", "name", "city_name", "county_name")


def _shop_brief(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in _BRIEF_FIELDS if row.get(key) not in (None, "")}


def execute(context: ToolContext, args: dict[str, Any]) -> ToolOutcome:
    """Return a compact confirmation for the model while committing full rows as an artifact.

    ``selected_shops`` is authoritative even when empty: an explicit empty list
    means the user asked to show nothing, not "fall back to candidates".
    """
    _ = context
    shops = list(args["selected_shops"])
    return ToolOutcome(
        output={
            "selected_shop_ids": list(args["selected_shop_ids"]),
            "shops": [_shop_brief(row) for row in shops],
        },
        artifacts=(Artifact("selected_shops", shops, display=True, scope="session"),),
    )
