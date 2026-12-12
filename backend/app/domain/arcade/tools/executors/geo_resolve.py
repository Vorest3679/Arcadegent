"""Executor for the map provider selection tool (``geo_resolve_tool``)."""

from __future__ import annotations

from app.agent.tools.spec import ToolContext


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def execute(context: ToolContext, args: dict[str, object]) -> dict[str, str]:
    """Resolve the provider from a province code, country code or coordinate."""
    tool = context.require("geo_resolve_tool")
    province_code = args.get("province_code")
    country_code = args.get("country_code")
    provider = tool.resolve_provider(
        province_code if isinstance(province_code, str) else None,
        country_code=country_code if isinstance(country_code, str) else None,
        lng=_number(args.get("lng")),
        lat=_number(args.get("lat")),
    )
    return {"provider": provider}
