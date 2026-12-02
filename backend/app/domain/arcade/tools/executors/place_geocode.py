"""Executor for the place/landmark geocoding tool (``place_geocode_tool``)."""

from __future__ import annotations

from app.agent.artifacts.model import Artifact
from app.agent.tools.base import ToolOutcome
from app.agent.tools.spec import ToolContext


def _optional_string(value: object) -> str | None:
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return None


def execute(context: ToolContext, args: dict[str, object]) -> ToolOutcome | dict[str, object]:
    """Resolve a station, landmark or address to a coordinate pair."""
    tool = context.require("place_geocode_tool")
    query = _optional_string(args.get("query"))
    if not query:
        return {"error": "place_geocode_invalid_query"}
    place = tool.geocode(
        query=query,
        country_code=_optional_string(args.get("country_code")),
        city_name=_optional_string(args.get("city_name")),
    )
    if place is None:
        return {"error": "place_not_found"}
    place_payload = {
        "lng": place.lng,
        "lat": place.lat,
        "coord_system": place.coord_system,
        "provider": place.provider,
        "name": place.name,
        "formatted_address": place.formatted_address,
        "country_code": place.country_code,
    }
    return ToolOutcome(
        output={"place": place_payload},
        artifacts=(Artifact("resolved_locations", [place_payload], scope="turn"),),
    )
