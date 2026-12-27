"""Shared connection and read-cache settings for Supabase-backed repositories."""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_SUPABASE_TIMEOUT_SECONDS = 8.0
DEFAULT_REGION_CACHE_TTL_SECONDS = 300.0
DEFAULT_REGION_CACHE_STALE_SECONDS = 1800.0
DEFAULT_REGION_CACHE_MAX_ENTRIES = 512
DEFAULT_SHOP_LIST_CACHE_TTL_SECONDS = 60.0
DEFAULT_SHOP_DETAIL_CACHE_TTL_SECONDS = 60.0
DEFAULT_SHOP_CACHE_STALE_SECONDS = 600.0
DEFAULT_SHOP_LIST_CACHE_MAX_ENTRIES = 512
DEFAULT_SHOP_DISTANCE_CACHE_MAX_ENTRIES = 128
DEFAULT_SHOP_DETAIL_CACHE_MAX_ENTRIES = 1024
DEFAULT_STALE_RETRY_INTERVAL_SECONDS = 15.0


@dataclass(frozen=True)
class SupabaseRepositoryConfig:
    """Connection and read-cache settings for Supabase runtime reads and writes."""

    url: str
    key: str
    timeout_seconds: float = DEFAULT_SUPABASE_TIMEOUT_SECONDS
    region_cache_ttl_seconds: float = DEFAULT_REGION_CACHE_TTL_SECONDS
    region_cache_stale_seconds: float = DEFAULT_REGION_CACHE_STALE_SECONDS
    region_cache_max_entries: int = DEFAULT_REGION_CACHE_MAX_ENTRIES
    shop_list_cache_ttl_seconds: float = DEFAULT_SHOP_LIST_CACHE_TTL_SECONDS
    shop_detail_cache_ttl_seconds: float = DEFAULT_SHOP_DETAIL_CACHE_TTL_SECONDS
    shop_cache_stale_seconds: float = DEFAULT_SHOP_CACHE_STALE_SECONDS
    shop_list_cache_max_entries: int = DEFAULT_SHOP_LIST_CACHE_MAX_ENTRIES
    shop_distance_cache_max_entries: int = DEFAULT_SHOP_DISTANCE_CACHE_MAX_ENTRIES
    shop_detail_cache_max_entries: int = DEFAULT_SHOP_DETAIL_CACHE_MAX_ENTRIES
    stale_retry_interval_seconds: float = DEFAULT_STALE_RETRY_INTERVAL_SECONDS
