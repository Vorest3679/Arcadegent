#!/usr/bin/env python3
"""Sync normalized ETL artifacts into Supabase through PostgREST."""

from __future__ import annotations

import argparse
import os
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import httpx

from scripts.etl.supabase_artifacts import (
    build_ingest_run_payload,
    build_merged_ingest_run,
    build_shop_payload,
    build_titles_from_shop_row,
    build_title_payload,
    load_json,
    load_jsonl,
    merged_catalog_id,
    merged_source_id,
)
from scripts.etl.supabase_geo import (
    build_geo_update_from_shop,
    load_geo_cache_updates,
    merge_geo_updates,
)
from scripts.etl.supabase_http import (
    REQUIRED_TABLES,
    SupabaseSchemaMissingError,
    patch_geo_updates,
    preflight_supabase_schema,
    request_supabase,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SHOPS_PATH = PROJECT_ROOT / "data/processed/bemanicn/arcade_shops.jsonl"
DEFAULT_TITLES_PATH = PROJECT_ROOT / "data/processed/bemanicn/arcade_titles.jsonl"
DEFAULT_INGEST_RUN_PATH = PROJECT_ROOT / "data/processed/bemanicn/ingest_run.json"
DEFAULT_GEO_CACHE_PATH = PROJECT_ROOT / "data/runtime/arcade_geo_cache.json"

# Compatibility surface for callers that imported helpers from this module.
__all__ = [
    "SyncConfig",
    "SyncResult",
    "SupabaseSchemaMissingError",
    "build_shop_payload",
    "build_title_payload",
    "build_titles_from_shop_row",
    "load_geo_cache_updates",
    "merged_source_id",
    "sync_supabase",
]


@dataclass(frozen=True)
class SyncConfig:
    supabase_url: str
    service_role_key: str
    shops_path: Path = DEFAULT_SHOPS_PATH
    titles_path: Path = DEFAULT_TITLES_PATH
    ingest_run_path: Path = DEFAULT_INGEST_RUN_PATH
    batch_size: int = 500
    timeout_seconds: float = 30.0
    dry_run: bool = False
    sync_geo_cache: bool = True
    geo_cache_path: Path | None = DEFAULT_GEO_CACHE_PATH
    geo_only: bool = False
    merged_mode: bool = False
    shop_ids: tuple[int, ...] = ()
    limit: int | None = None
    batch_id: str | None = None


@dataclass(frozen=True)
class SyncResult:
    shops: int
    titles: int
    touched_shops: int
    geo_updates: int
    ingest_run_batch_id: str | None
    dry_run: bool
    geo_only: bool = False


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sync normalized arcade ETL artifacts to Supabase.")
    parser.add_argument("--shops-path", type=Path, default=DEFAULT_SHOPS_PATH)
    parser.add_argument("--titles-path", type=Path, default=DEFAULT_TITLES_PATH)
    parser.add_argument("--ingest-run-path", type=Path, default=DEFAULT_INGEST_RUN_PATH)
    parser.add_argument("--supabase-url", default=None)
    parser.add_argument("--service-role-key", default=None)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--timeout-seconds", type=float, default=30.0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--geo-cache-path",
        type=Path,
        default=DEFAULT_GEO_CACHE_PATH,
        help="Runtime arcade geo cache JSON path used to backfill stable coordinates.",
    )
    parser.add_argument(
        "--skip-geo-cache",
        action="store_true",
        help="Do not patch Supabase coordinates from the runtime geo cache.",
    )
    parser.add_argument(
        "--geo-only",
        action="store_true",
        help="Only patch coordinate columns on arcade_shops; do not upsert shops, titles, or ingest runs.",
    )
    parser.add_argument(
        "--merged",
        action="store_true",
        help="Import a merged JSONL (embedded arcades, global id) instead of BEMANICN artifacts.",
    )
    parser.add_argument(
        "--shop-ids",
        default="",
        help="Comma-separated merged shop ids to import (small batches).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Import at most this many shops after filtering.",
    )
    parser.add_argument(
        "--batch-id",
        default=None,
        help="ingest_runs batch id and arcade_shops.ingest_batch_id; generated when omitted.",
    )
    return parser.parse_args()


def _load_dotenv_if_exists() -> None:
    dotenv_path = PROJECT_ROOT / ".env"
    if not dotenv_path.exists():
        return
    try:
        lines = dotenv_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        raw = line.strip()
        if not raw or raw.startswith("#") or "=" not in raw:
            continue
        key, value = raw.split("=", 1)
        key = key.strip()
        if key:
            os.environ.setdefault(key, value.strip().strip("'").strip('"'))


def chunked(rows: list[dict[str, Any]], batch_size: int) -> Iterable[list[dict[str, Any]]]:
    safe_size = max(1, batch_size)
    for index in range(0, len(rows), safe_size):
        yield rows[index : index + safe_size]


def sync_supabase(config: SyncConfig, *, client: httpx.Client | None = None) -> SyncResult:
    if not config.shops_path.exists():
        raise FileNotFoundError(f"shops artifact not found: {config.shops_path}")
    if not config.merged_mode and not config.geo_only and not config.titles_path.exists():
        raise FileNotFoundError(f"titles artifact not found: {config.titles_path}")
    if not config.merged_mode and not config.geo_only and not config.ingest_run_path.exists():
        raise FileNotFoundError(f"ingest run artifact not found: {config.ingest_run_path}")

    shop_rows = load_jsonl(config.shops_path)
    if config.shop_ids:
        wanted = set(config.shop_ids)
        shop_rows = [row for row in shop_rows if merged_catalog_id(row) in wanted]
        missing = wanted - {merged_catalog_id(row) for row in shop_rows}
        if missing:
            raise ValueError(f"shop ids not found in {config.shops_path}: {sorted(missing)}")
    if config.limit is not None:
        shop_rows = shop_rows[: max(0, config.limit)]

    batch_id = config.batch_id
    if config.merged_mode and not batch_id:
        batch_id = "merged-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    shops = [build_shop_payload(row, batch_id=batch_id) for row in shop_rows]
    if config.merged_mode:
        titles = [] if config.geo_only else [
            title
            for row in shop_rows
            for title in build_titles_from_shop_row(row, batch_id=batch_id or "unknown")
        ]
    else:
        titles = [] if config.geo_only else [
            build_title_payload(row, batch_id=batch_id) for row in load_jsonl(config.titles_path)
        ]
    if config.geo_only:
        ingest_run: dict[str, Any] = {}
    elif config.merged_mode:
        ingest_run = build_merged_ingest_run(
            batch_id=batch_id or "unknown",
            shops=len(shops),
            titles=len(titles),
            shops_path=config.shops_path,
            shop_ids=config.shop_ids,
            limit=config.limit,
        )
    else:
        ingest_run = build_ingest_run_payload(load_json(config.ingest_run_path))
    geo_updates = merge_geo_updates(
        # Merged shop upserts already include coordinates, so only patch from
        # the legacy cache when explicitly enabled.
        [] if config.merged_mode else [
            update for row in shop_rows if (update := build_geo_update_from_shop(row)) is not None
        ],
        load_geo_cache_updates(config.geo_cache_path)
        if config.sync_geo_cache and not config.merged_mode else [],
    )
    touched_by_source: dict[str, set[int]] = defaultdict(set)
    for shop in shops:
        source = shop.get("source")
        source_id = shop.get("source_id")
        if isinstance(source, str) and isinstance(source_id, int):
            touched_by_source[source].add(source_id)

    if config.dry_run:
        return SyncResult(
            shops=len(shops),
            titles=len(titles),
            touched_shops=sum(len(values) for values in touched_by_source.values()),
            geo_updates=len(geo_updates),
            ingest_run_batch_id=ingest_run.get("batch_id") if isinstance(ingest_run.get("batch_id"), str) else None,
            dry_run=True,
            geo_only=config.geo_only,
        )

    base_url = config.supabase_url.rstrip("/")
    if not base_url:
        raise ValueError("supabase_url_required")
    if not config.service_role_key:
        raise ValueError("supabase_service_role_key_required")

    owns_client = client is None
    active_client = client or httpx.Client(timeout=config.timeout_seconds)
    try:
        preflight_supabase_schema(
            active_client,
            base_url=base_url,
            key=config.service_role_key,
            tables=("arcade_shops",) if config.geo_only else REQUIRED_TABLES,
            merged_mode=config.merged_mode,
        )

        if config.geo_only:
            patch_geo_updates(
                active_client,
                base_url=base_url,
                api_key=config.service_role_key,
                geo_updates=geo_updates,
            )
            return SyncResult(
                shops=len(shops),
                titles=0,
                touched_shops=len(geo_updates),
                geo_updates=len(geo_updates),
                ingest_run_batch_id=None,
                dry_run=False,
                geo_only=True,
            )

        for batch in chunked(shops, config.batch_size):
            request_supabase(
                active_client,
                method="POST",
                url=f"{base_url}/rest/v1/arcade_shops",
                params={"on_conflict": "source,source_id"},
                key=config.service_role_key,
                json_payload=batch,
                prefer="resolution=merge-duplicates,return=minimal",
            )

        patch_geo_updates(
            active_client,
            base_url=base_url,
            api_key=config.service_role_key,
            geo_updates=geo_updates,
        )

        for source, source_ids in touched_by_source.items():
            sorted_ids = sorted(source_ids)
            for index in range(0, len(sorted_ids), config.batch_size):
                batch_ids = sorted_ids[index : index + config.batch_size]
                if not batch_ids:
                    continue
                request_supabase(
                    active_client,
                    method="DELETE",
                    url=f"{base_url}/rest/v1/arcade_titles",
                    params={
                        "source": f"eq.{source}",
                        "source_id": f"in.({','.join(str(item) for item in batch_ids)})",
                    },
                    key=config.service_role_key,
                )

        for batch in chunked(titles, config.batch_size):
            request_supabase(
                active_client,
                method="POST",
                url=f"{base_url}/rest/v1/arcade_titles",
                key=config.service_role_key,
                json_payload=batch,
            )

        request_supabase(
            active_client,
            method="POST",
            url=f"{base_url}/rest/v1/ingest_runs",
            params={"on_conflict": "batch_id"},
            key=config.service_role_key,
            json_payload=[ingest_run],
            prefer="resolution=merge-duplicates,return=minimal",
        )
    finally:
        if owns_client:
            active_client.close()

    return SyncResult(
        shops=len(shops),
        titles=len(titles),
        touched_shops=sum(len(values) for values in touched_by_source.values()),
        geo_updates=len(geo_updates),
        ingest_run_batch_id=ingest_run.get("batch_id") if isinstance(ingest_run.get("batch_id"), str) else None,
        dry_run=False,
        geo_only=False,
    )


def config_from_args(args: argparse.Namespace) -> SyncConfig:
    _load_dotenv_if_exists()
    return SyncConfig(
        supabase_url=args.supabase_url or os.getenv("SUPABASE_URL", ""),
        service_role_key=args.service_role_key or os.getenv("SUPABASE_SERVICE_ROLE_KEY", ""),
        shops_path=args.shops_path,
        titles_path=args.titles_path,
        ingest_run_path=args.ingest_run_path,
        batch_size=args.batch_size,
        timeout_seconds=args.timeout_seconds,
        dry_run=args.dry_run,
        sync_geo_cache=not args.skip_geo_cache,
        geo_cache_path=args.geo_cache_path,
        geo_only=args.geo_only,
        merged_mode=args.merged,
        shop_ids=tuple(
            int(part.strip())
            for part in str(args.shop_ids or "").split(",")
            if part.strip()
        ),
        limit=args.limit,
        batch_id=args.batch_id,
    )


def main() -> None:
    result = sync_supabase(config_from_args(parse_args()))
    print(
        "[ok] "
        f"dry_run={result.dry_run} "
        f"shops={result.shops} "
        f"titles={result.titles} "
        f"touched_shops={result.touched_shops} "
        f"geo_updates={result.geo_updates} "
        f"batch_id={result.ingest_run_batch_id}",
        f"geo_only={result.geo_only}",
        flush=True,
    )


if __name__ == "__main__":
    main()
