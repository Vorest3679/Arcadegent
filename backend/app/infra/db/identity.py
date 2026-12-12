"""Shop identity helpers shared by repositories and projections."""

from __future__ import annotations

from typing import Any, Mapping


def shop_id_of(row: Mapping[str, Any]) -> int | None:
    """Return the merged catalog id.

    ``source_id`` is read only as a legacy fallback for rows produced before the
    merged catalog existed (and for the single-source Supabase read model). New
    rows always carry ``id``.
    """
    value = row.get("id")
    if value is None:
        value = row.get("source_id")
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
