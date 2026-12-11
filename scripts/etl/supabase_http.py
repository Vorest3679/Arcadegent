"""PostgREST transport, schema preflight and error mapping for Supabase sync."""

from __future__ import annotations

import json
from typing import Any, Iterable

import httpx

REQUIRED_TABLES = ("arcade_shops", "arcade_titles", "ingest_runs")


class SupabaseSchemaMissingError(RuntimeError):
    """Raised when the target Supabase project has not applied required migrations."""


def _headers(key: str, *, prefer: str = "return=minimal") -> dict[str, str]:
    return {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Prefer": prefer,
    }


def _schema_missing_message(*, table: str, raw_error: str) -> str:
    return (
        f"supabase_schema_missing: public.{table} is not available through PostgREST.\n"
        "Apply migrations under supabase/migrations/ (recommended: `pnpm run supabase:init` or "
        "`supabase db push`), including in order:\n"
        "  1. supabase/migrations/20260220_000001_init_arcade_schema.sql\n"
        "  2. supabase/migrations/20260416_000001_arcade_runtime_rpc.sql\n"
        "  3. supabase/migrations/20261129_000001_arcade_merged_catalog.sql\n"
        "  4. supabase/migrations/20261130_000001_fix_merged_catalog_search.sql\n"
        "  5. supabase/migrations/20261201_000001_widen_arcade_region_codes.sql\n"
        "  6. supabase/migrations/20261204_000001_global_regions_and_titles.sql\n"
        "  7. supabase/migrations/20261210_000001_optimize_arcade_search_indexes_and_rpc.sql\n"
        "Then wait a few seconds for Supabase/PostgREST to refresh its schema cache and rerun sync.\n"
        f"Original Supabase error: {raw_error}"
    )


def _raise_for_supabase_error(
    *,
    method: str,
    url: str,
    status_code: int,
    text: str,
) -> None:
    table = url.rstrip("/").rsplit("/", 1)[-1]
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = {}
    code = payload.get("code") if isinstance(payload, dict) else None
    message = payload.get("message") if isinstance(payload, dict) else None
    if code in {"PGRST204", "PGRST205"} or (
        isinstance(message, str)
        and ("Could not find the table" in message or "Could not find the '" in message)
    ):
        raise SupabaseSchemaMissingError(_schema_missing_message(table=table, raw_error=text[:500]))
    raise RuntimeError(f"supabase_sync_failed:{method}:{url}:{status_code}:{text[:500]}")


def request_supabase(
    client: httpx.Client,
    *,
    method: str,
    url: str,
    key: str,
    json_payload: Any | None = None,
    params: dict[str, str] | None = None,
    prefer: str = "return=minimal",
) -> None:
    response = client.request(
        method,
        url,
        headers=_headers(key, prefer=prefer),
        params=params,
        json=json_payload,
    )
    if response.status_code >= 400:
        _raise_for_supabase_error(
            method=method,
            url=url,
            status_code=response.status_code,
            text=response.text,
        )


def preflight_supabase_schema(
    client: httpx.Client,
    *,
    base_url: str,
    key: str,
    tables: Iterable[str] = REQUIRED_TABLES,
    merged_mode: bool = False,
) -> None:
    """Check required tables and columns before sending large write batches."""
    for table in tables:
        request_supabase(
            client,
            method="GET",
            url=f"{base_url}/rest/v1/{table}",
            params={"select": "*", "limit": "1"},
            key=key,
        )
    if merged_mode:
        request_supabase(
            client,
            method="GET",
            url=f"{base_url}/rest/v1/arcade_shops",
            params={
                "select": "catalog_id,country_code,opening_hours,region_path,coord_system",
                "limit": "1",
            },
            key=key,
        )


def patch_geo_updates(
    client: httpx.Client,
    *,
    base_url: str,
    api_key: str,
    geo_updates: list[dict[str, Any]],
) -> None:
    """Patch stable coordinate columns without touching other shop fields."""
    for update in geo_updates:
        source = update.get("source")
        source_id = update.get("source_id")
        if not isinstance(source, str) or not isinstance(source_id, int):
            continue
        payload = {
            key: value
            for key, value in update.items()
            if key not in {"source", "source_id"} and value is not None
        }
        if not payload:
            continue
        request_supabase(
            client,
            method="PATCH",
            url=f"{base_url}/rest/v1/arcade_shops",
            params={
                "source": f"eq.{source}",
                "source_id": f"eq.{source_id}",
            },
            key=api_key,
            json_payload=payload,
        )
