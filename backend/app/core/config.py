"""Configuration layer: load runtime settings from environment variables."""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from app.infra.db.online.config import (
    DEFAULT_REGION_CACHE_STALE_SECONDS,
    DEFAULT_REGION_CACHE_TTL_SECONDS,
    DEFAULT_SHOP_CACHE_STALE_SECONDS,
    DEFAULT_SHOP_DETAIL_CACHE_TTL_SECONDS,
    DEFAULT_SHOP_LIST_CACHE_TTL_SECONDS,
    DEFAULT_SUPABASE_TIMEOUT_SECONDS,
)
from app.protocol.client_session import (
    DEFAULT_CLIENT_CHECKPOINT_MAX_BYTES,
    DEFAULT_CLIENT_CHECKPOINT_TTL_SECONDS,
    DEFAULT_CLIENT_SNAPSHOT_MAX_BYTES,
    DEFAULT_CLIENT_SNAPSHOT_MAX_TURNS,
)
from app.protocol.image_validation import (
    DEFAULT_IMAGE_MAX_BYTES,
    DEFAULT_IMAGE_MAX_COUNT,
    DEFAULT_IMAGE_MAX_TOTAL_BYTES,
    HARD_MAX_IMAGE_BYTES,
    HARD_MAX_IMAGE_COUNT,
    HARD_MAX_IMAGE_TOTAL_BYTES,
    compute_chat_body_limit_bytes,
)


_WINDOWS_ABS_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
# parents[3] is the repository root. Agent resource defaults are anchored here so
# they do not depend on the working directory (tests run from the repository
# root, the container from ``backend/``).
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_AGENT_HOST_DIR = _PROJECT_ROOT / "backend" / "app" / "agent_host"


def _is_absolute_path_like(path_like: str) -> bool:
    if _WINDOWS_ABS_PATH_RE.match(path_like):
        return True
    return Path(path_like).is_absolute()


def _resolve_path(path_like: str) -> Path:
    candidate = Path(path_like)
    if _is_absolute_path_like(path_like):
        return candidate
    if candidate.exists():
        return candidate
    project_root = Path(__file__).resolve().parents[3]
    rooted = project_root / candidate
    if rooted.exists():
        return rooted
    return candidate


def _resolve_project_path(path_like: str) -> Path:
    candidate = Path(path_like)
    if _is_absolute_path_like(path_like):
        return candidate
    project_root = Path(__file__).resolve().parents[3]
    return project_root / candidate


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_optional_positive_int(name: str, default: int | None) -> int | None:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"", "none", "null", "unlimited", "0"}:
        return None
    try:
        value = int(normalized)
    except ValueError as exc:
        raise ValueError(f"invalid_{name.lower()}") from exc
    if value < 0:
        raise ValueError(f"invalid_{name.lower()}")
    return value if value > 0 else None


def _env_optional_positive_float(name: str, default: float | None) -> float | None:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"", "none", "null", "unlimited", "0", "0.0"}:
        return None
    try:
        value = float(normalized)
    except ValueError as exc:
        raise ValueError(f"invalid_{name.lower()}") from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"invalid_{name.lower()}")
    return value if value > 0 else None


def _is_deepseek_url(url_like: str) -> bool:
    try:
        parsed = urlparse(url_like)
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    if not host or not re.fullmatch(r"[a-z0-9.-]+", host):
        return False
    return host == "deepseek.com" or host.endswith(".deepseek.com")


def _parse_public_site_url(raw: str) -> str:
    """Validate optional canonical site origin used in public discovery files."""
    normalized = raw.strip()
    if not normalized:
        return ""
    if any(ch.isspace() for ch in normalized):
        raise ValueError("invalid_public_site_url")
    try:
        parsed = urlparse(normalized)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("invalid_public_site_url") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("invalid_public_site_url")
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def _choice(name: str, default: str, allowed: set[str]) -> str:
    raw = (os.getenv(name) or default).strip().lower()
    if raw not in allowed:
        raise ValueError(f"invalid_{name.lower()}:{raw}")
    return raw


def _load_dotenv_if_exists() -> None:
    """加载项目根目录下的 .env 文件（如果存在），将其中的键值对设置到环境变量中，供后续配置加载使用。"""
    project_root = Path(__file__).resolve().parents[3]
    dotenv_path = project_root / ".env"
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
        if not key:
            continue
        parsed = value.strip().strip("'").strip('"')
        os.environ.setdefault(key, parsed)


@dataclass(frozen=True)
class Settings:
    """Immutable application settings used across API/runtime layers."""

    app_name: str = "Arcadegent Agent API"
    app_version: str = "0.1.0"
    env: str = "dev"
    log_level: str = "INFO"
    host: str = "0.0.0.0"
    port: int = 8000
    cors_allow_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    arcade_data_source: Literal["jsonl", "supabase"] = "jsonl"
    data_jsonl_path: Path = Path("datasets/arcades/arcades.jsonl")
    session_storage: Literal["auto", "client", "memory", "supabase"] = "client"
    client_checkpoint_ttl_seconds: float = DEFAULT_CLIENT_CHECKPOINT_TTL_SECONDS
    client_checkpoint_max_bytes: int = DEFAULT_CLIENT_CHECKPOINT_MAX_BYTES
    client_snapshot_max_bytes: int = DEFAULT_CLIENT_SNAPSHOT_MAX_BYTES
    client_snapshot_max_turns: int = DEFAULT_CLIENT_SNAPSHOT_MAX_TURNS
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_timeout_seconds: float = DEFAULT_SUPABASE_TIMEOUT_SECONDS
    supabase_region_cache_ttl_seconds: float = DEFAULT_REGION_CACHE_TTL_SECONDS
    supabase_region_cache_stale_seconds: float = DEFAULT_REGION_CACHE_STALE_SECONDS
    supabase_shop_list_cache_ttl_seconds: float = DEFAULT_SHOP_LIST_CACHE_TTL_SECONDS
    supabase_shop_detail_cache_ttl_seconds: float = DEFAULT_SHOP_DETAIL_CACHE_TTL_SECONDS
    supabase_shop_cache_stale_seconds: float = DEFAULT_SHOP_CACHE_STALE_SECONDS
    replay_buffer_size: int = 2000
    sse_keepalive_seconds: float = 1.0
    sse_max_duration_seconds: float = 900.0
    sse_max_connections_per_client: int = 4
    sse_max_connections_per_ip: int = 8
    sse_max_total_connections: int = 200
    sse_max_replay_events: int = 500
    session_token_secret: str = ""
    internal_health_token: str = ""
    enable_api_docs: bool | None = None
    public_site_url: str = ""
    public_api_enabled: bool = False
    public_api_principal_pepper: str = ""
    public_api_requests_per_minute: int = 60
    public_api_max_streams_per_principal: int = 4
    public_api_max_streams_per_ip: int = 8
    public_api_sync_timeout_seconds: float = 120.0
    public_api_preflight_timeout_seconds: float = 5.0
    public_api_preflight_cache_seconds: float = 45.0
    reverse_geocode_requests_per_minute: int = 30
    arcade_list_requests_per_minute: int = 120
    identity_requests_per_minute: int = 30
    session_api_requests_per_minute: int = 180
    max_request_body_bytes: int = 256 * 1024
    image_max_count: int = DEFAULT_IMAGE_MAX_COUNT
    image_max_bytes: int = DEFAULT_IMAGE_MAX_BYTES
    image_max_total_bytes: int = DEFAULT_IMAGE_MAX_TOTAL_BYTES
    chat_max_request_body_bytes: int | None = None
    enable_provider_fallback: bool = True
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-flash"
    llm_timeout_seconds: float = 20.0
    llm_temperature: float = 0.2
    llm_max_tokens: int = 32768
    # None = auto-discover model context_window dynamically from GET {LLM_BASE_URL}/models.
    llm_context_window_tokens: int | None = None
    llm_stream: bool = False
    asr_enabled: bool = True
    # Empty falls back to LLM_API_KEY when LLM_BASE_URL points at DeepSeek.
    asr_api_key: str = ""
    asr_base_url: str = "https://api.deepseek.com"
    asr_timeout_seconds: float = 60.0
    asr_max_audio_bytes: int = 8 * 1024 * 1024
    asr_max_duration_seconds: float = 120.0
    asr_requests_per_minute: int = 15
    web_fetch_enabled: bool = True
    # Empty falls back to LLM_API_KEY when LLM_BASE_URL and WEB_FETCH_BASE_URL point at DeepSeek.
    web_fetch_api_key: str = ""
    web_fetch_base_url: str = "https://api.deepseek.com"
    web_fetch_timeout_seconds: float = 15.0
    web_fetch_max_content_chars: int = 12000
    web_fetch_max_title_chars: int = 512
    web_fetch_max_response_bytes: int = 2 * 1024 * 1024
    web_fetch_requests_per_minute: int = 20
    web_fetch_max_calls_per_run: int = 5
    web_search_enabled: bool = True
    web_search_api_key: str = ""
    web_search_base_url: str = ""
    web_search_timeout_seconds: float = 15.0
    web_search_default_count: int = 10
    web_search_max_count: int = 20
    web_search_max_summary_chars: int = 1000
    web_search_max_response_bytes: int = 2 * 1024 * 1024
    web_search_requests_per_minute: int = 20
    web_search_max_calls_per_run: int = 5
    agent_worker_max_steps: int = 64
    agent_step_timeout_seconds: float | None = 180.0
    agent_max_consecutive_same_tool_calls: int = 5
    agent_compaction_threshold: float = 0.85
    agent_context_window: int | None = None
    agent_provider_profiles_file: Path = _AGENT_HOST_DIR / "provider_profiles.yaml"
    agent_provider_profile: str = "default"
    agent_plugins_file: Path = _PROJECT_ROOT / "backend" / "plugins.yaml"
    mcp_default_timeout_seconds: float = 10.0
    mcp_allow_untrusted_stdio: bool = False
    amap_api_key: str = ""
    amap_base_url: str = "https://restapi.amap.com"
    amap_timeout_seconds: float = 8.0
    # Personal AMap accounts have a 3 QPS limit shared across REST and MCP.
    amap_max_qps: float = 2.8
    amap_max_queue_size: int = 30
    amap_max_wait_seconds: float = 8.0
    global_route_provider: Literal["auto", "tomtom", "geoapify"] = "auto"
    global_reverse_geocoder: Literal["auto", "tomtom", "geoapify"] = "auto"
    global_place_geocoder: Literal["auto", "geoapify", "tomtom"] = "auto"
    tomtom_api_key: str = ""
    tomtom_base_url: str = "https://api.tomtom.com"
    geoapify_api_key: str = ""
    geoapify_base_url: str = "https://api.geoapify.com"
    global_map_timeout_seconds: float = 8.0
    reverse_geocode_cache_seconds: float = 600.0
    reverse_geocode_grid_degrees: float = 0.001
    arcade_geo_cache_path: Path = Path("data/runtime/arcade_geo_cache.json")
    arcade_geo_sync_limit: int = 8
    arcade_geo_max_workers: int = 4
    arcade_geo_request_timeout_seconds: float = 1.2

    @property
    def effective_chat_max_request_body_bytes(self) -> int:
        if self.chat_max_request_body_bytes is not None:
            return max(self.max_request_body_bytes, self.chat_max_request_body_bytes)
        base = compute_chat_body_limit_bytes(
            base_body_bytes=self.max_request_body_bytes,
            image_max_total_bytes=self.image_max_total_bytes,
        )
        if self.session_storage in {"auto", "client"}:
            return base + self.client_snapshot_max_bytes
        return base

    @classmethod
    def from_env(cls) -> "Settings":
        """Create settings from process env with deterministic defaults."""
        _load_dotenv_if_exists()
        arcade_data_source = os.getenv("ARCADE_DATA_SOURCE", cls.arcade_data_source).strip().lower()
        if arcade_data_source not in {"jsonl", "supabase"}:
            raise ValueError(f"invalid_arcade_data_source:{arcade_data_source}")
        supabase_timeout_seconds = float(
            os.getenv("SUPABASE_TIMEOUT_SECONDS", str(cls.supabase_timeout_seconds))
        )
        if not math.isfinite(supabase_timeout_seconds) or supabase_timeout_seconds <= 0:
            raise ValueError("invalid_supabase_timeout_seconds")
        supabase_region_cache_ttl_seconds = float(
            os.getenv(
                "SUPABASE_REGION_CACHE_TTL_SECONDS",
                str(cls.supabase_region_cache_ttl_seconds),
            )
        )
        if not math.isfinite(supabase_region_cache_ttl_seconds) or supabase_region_cache_ttl_seconds < 0:
            raise ValueError("invalid_supabase_region_cache_ttl_seconds")
        supabase_region_cache_stale_seconds = float(
            os.getenv(
                "SUPABASE_REGION_CACHE_STALE_SECONDS",
                str(cls.supabase_region_cache_stale_seconds),
            )
        )
        if not math.isfinite(supabase_region_cache_stale_seconds) or supabase_region_cache_stale_seconds < 0:
            raise ValueError("invalid_supabase_region_cache_stale_seconds")
        supabase_shop_list_cache_ttl_seconds = float(
            os.getenv(
                "SUPABASE_SHOP_LIST_CACHE_TTL_SECONDS",
                str(cls.supabase_shop_list_cache_ttl_seconds),
            )
        )
        if not math.isfinite(supabase_shop_list_cache_ttl_seconds) or supabase_shop_list_cache_ttl_seconds < 0:
            raise ValueError("invalid_supabase_shop_list_cache_ttl_seconds")
        supabase_shop_detail_cache_ttl_seconds = float(
            os.getenv(
                "SUPABASE_SHOP_DETAIL_CACHE_TTL_SECONDS",
                str(cls.supabase_shop_detail_cache_ttl_seconds),
            )
        )
        if (
            not math.isfinite(supabase_shop_detail_cache_ttl_seconds)
            or supabase_shop_detail_cache_ttl_seconds < 0
        ):
            raise ValueError("invalid_supabase_shop_detail_cache_ttl_seconds")
        supabase_shop_cache_stale_seconds = float(
            os.getenv(
                "SUPABASE_SHOP_CACHE_STALE_SECONDS",
                str(cls.supabase_shop_cache_stale_seconds),
            )
        )
        if not math.isfinite(supabase_shop_cache_stale_seconds) or supabase_shop_cache_stale_seconds < 0:
            raise ValueError("invalid_supabase_shop_cache_stale_seconds")
        llm_api_key = os.getenv("LLM_API_KEY", cls.llm_api_key)
        llm_base_url = os.getenv("LLM_BASE_URL", cls.llm_base_url)
        # Speech input calls DeepSeek's ASR endpoint. Reuse the chat key only
        # when both providers are DeepSeek hosts; never forward the chat key to
        # a custom ASR proxy or a lookalike host.
        asr_base_url = os.getenv("ASR_BASE_URL", cls.asr_base_url).strip()
        asr_api_key = os.getenv("ASR_API_KEY", cls.asr_api_key).strip()
        if (
            not asr_api_key
            and _is_deepseek_url(llm_base_url)
            and _is_deepseek_url(asr_base_url)
        ):
            asr_api_key = llm_api_key.strip()
        asr_timeout_seconds = float(
            os.getenv("ASR_TIMEOUT_SECONDS", str(cls.asr_timeout_seconds))
        )
        if not math.isfinite(asr_timeout_seconds) or asr_timeout_seconds <= 0:
            raise ValueError("invalid_asr_timeout_seconds")
        asr_max_audio_bytes = int(
            os.getenv("ASR_MAX_AUDIO_BYTES", str(cls.asr_max_audio_bytes))
        )
        if asr_max_audio_bytes <= 0:
            raise ValueError("invalid_asr_max_audio_bytes")
        asr_max_duration_seconds = float(
            os.getenv("ASR_MAX_DURATION_SECONDS", str(cls.asr_max_duration_seconds))
        )
        if (
            not math.isfinite(asr_max_duration_seconds)
            or asr_max_duration_seconds <= 0
        ):
            raise ValueError("invalid_asr_max_duration_seconds")
        asr_requests_per_minute = int(
            os.getenv("ASR_REQUESTS_PER_MINUTE", str(cls.asr_requests_per_minute))
        )
        if asr_requests_per_minute < 1:
            raise ValueError("invalid_asr_requests_per_minute")
        # Web fetch calls the standalone DeepSeek Fetch endpoint. Same key
        # reuse rule as ASR: only when both hosts are official DeepSeek https.
        web_fetch_base_url = os.getenv("WEB_FETCH_BASE_URL", cls.web_fetch_base_url).strip()
        try:
            parsed_fetch_base = urlparse(web_fetch_base_url)
            _ = parsed_fetch_base.port
        except ValueError:
            raise ValueError("invalid_web_fetch_base_url") from None
        if parsed_fetch_base.scheme not in {"http", "https"} or not parsed_fetch_base.hostname:
            raise ValueError("invalid_web_fetch_base_url")
        web_fetch_api_key = os.getenv("WEB_FETCH_API_KEY", cls.web_fetch_api_key).strip()
        if (
            not web_fetch_api_key
            and _is_deepseek_url(llm_base_url)
            and _is_deepseek_url(web_fetch_base_url)
        ):
            web_fetch_api_key = llm_api_key.strip()
        web_fetch_timeout_seconds = float(
            os.getenv("WEB_FETCH_TIMEOUT_SECONDS", str(cls.web_fetch_timeout_seconds))
        )
        if not math.isfinite(web_fetch_timeout_seconds) or web_fetch_timeout_seconds <= 0:
            raise ValueError("invalid_web_fetch_timeout_seconds")
        web_fetch_max_content_chars = int(
            os.getenv("WEB_FETCH_MAX_CONTENT_CHARS", str(cls.web_fetch_max_content_chars))
        )
        if web_fetch_max_content_chars <= 0:
            raise ValueError("invalid_web_fetch_max_content_chars")
        web_fetch_max_title_chars = int(
            os.getenv("WEB_FETCH_MAX_TITLE_CHARS", str(cls.web_fetch_max_title_chars))
        )
        if web_fetch_max_title_chars <= 0:
            raise ValueError("invalid_web_fetch_max_title_chars")
        web_fetch_max_response_bytes = int(
            os.getenv("WEB_FETCH_MAX_RESPONSE_BYTES", str(cls.web_fetch_max_response_bytes))
        )
        if web_fetch_max_response_bytes <= 0:
            raise ValueError("invalid_web_fetch_max_response_bytes")
        web_fetch_requests_per_minute = int(
            os.getenv("WEB_FETCH_REQUESTS_PER_MINUTE", str(cls.web_fetch_requests_per_minute))
        )
        if web_fetch_requests_per_minute < 1:
            raise ValueError("invalid_web_fetch_requests_per_minute")
        web_fetch_max_calls_per_run = int(
            os.getenv("WEB_FETCH_MAX_CALLS_PER_RUN", str(cls.web_fetch_max_calls_per_run))
        )
        if web_fetch_max_calls_per_run < 1:
            raise ValueError("invalid_web_fetch_max_calls_per_run")
        # Web search calls the standalone DeepSeek Search endpoint. When
        # WEB_SEARCH_BASE_URL is unset it inherits WEB_FETCH_BASE_URL; key
        # reuse follows the same DeepSeek-host-only rule.
        web_search_base_url = os.getenv("WEB_SEARCH_BASE_URL", cls.web_search_base_url).strip()
        effective_search_base = web_search_base_url or web_fetch_base_url
        try:
            parsed_search_base = urlparse(effective_search_base)
            _ = parsed_search_base.port
        except ValueError:
            raise ValueError("invalid_web_search_base_url") from None
        if parsed_search_base.scheme not in {"http", "https"} or not parsed_search_base.hostname:
            raise ValueError("invalid_web_search_base_url")
        web_search_api_key = os.getenv("WEB_SEARCH_API_KEY", cls.web_search_api_key).strip()
        if not web_search_api_key and (
            not web_search_base_url
            or (_is_deepseek_url(web_fetch_base_url) and _is_deepseek_url(effective_search_base))
        ):
            web_search_api_key = web_fetch_api_key
        if (
            not web_search_api_key
            and _is_deepseek_url(llm_base_url)
            and _is_deepseek_url(effective_search_base)
        ):
            web_search_api_key = llm_api_key.strip()
        web_search_timeout_seconds = float(
            os.getenv("WEB_SEARCH_TIMEOUT_SECONDS", str(cls.web_search_timeout_seconds))
        )
        if not math.isfinite(web_search_timeout_seconds) or web_search_timeout_seconds <= 0:
            raise ValueError("invalid_web_search_timeout_seconds")
        web_search_max_count = int(
            os.getenv("WEB_SEARCH_MAX_COUNT", str(cls.web_search_max_count))
        )
        if web_search_max_count < 1 or web_search_max_count > 50:
            raise ValueError("invalid_web_search_max_count")
        web_search_default_count = int(
            os.getenv("WEB_SEARCH_DEFAULT_COUNT", str(cls.web_search_default_count))
        )
        if web_search_default_count < 1 or web_search_default_count > web_search_max_count:
            raise ValueError("invalid_web_search_default_count")
        web_search_max_summary_chars = int(
            os.getenv("WEB_SEARCH_MAX_SUMMARY_CHARS", str(cls.web_search_max_summary_chars))
        )
        if web_search_max_summary_chars <= 0:
            raise ValueError("invalid_web_search_max_summary_chars")
        web_search_max_response_bytes = int(
            os.getenv("WEB_SEARCH_MAX_RESPONSE_BYTES", str(cls.web_search_max_response_bytes))
        )
        if web_search_max_response_bytes <= 0:
            raise ValueError("invalid_web_search_max_response_bytes")
        web_search_requests_per_minute = int(
            os.getenv("WEB_SEARCH_REQUESTS_PER_MINUTE", str(cls.web_search_requests_per_minute))
        )
        if web_search_requests_per_minute < 1:
            raise ValueError("invalid_web_search_requests_per_minute")
        web_search_max_calls_per_run = int(
            os.getenv("WEB_SEARCH_MAX_CALLS_PER_RUN", str(cls.web_search_max_calls_per_run))
        )
        if web_search_max_calls_per_run < 1:
            raise ValueError("invalid_web_search_max_calls_per_run")
        raw_enable_docs = os.getenv("ENABLE_API_DOCS")
        enable_api_docs = (
            raw_enable_docs.strip().lower() in {"1", "true", "yes", "on"}
            if raw_enable_docs is not None and raw_enable_docs.strip() != ""
            else None
        )
        sse_max_duration_seconds = float(
            os.getenv("SSE_MAX_DURATION_SECONDS", str(cls.sse_max_duration_seconds))
        )
        if not math.isfinite(sse_max_duration_seconds) or sse_max_duration_seconds <= 0:
            raise ValueError("invalid_sse_max_duration_seconds")
        sse_max_connections_per_client = int(
            os.getenv("SSE_MAX_CONNECTIONS_PER_CLIENT", str(cls.sse_max_connections_per_client))
        )
        sse_max_connections_per_ip = int(
            os.getenv("SSE_MAX_CONNECTIONS_PER_IP", str(cls.sse_max_connections_per_ip))
        )
        sse_max_total_connections = int(
            os.getenv("SSE_MAX_TOTAL_CONNECTIONS", str(cls.sse_max_total_connections))
        )
        sse_max_replay_events = int(
            os.getenv("SSE_MAX_REPLAY_EVENTS", str(cls.sse_max_replay_events))
        )
        if (
            sse_max_connections_per_client < 1
            or sse_max_connections_per_ip < 1
            or sse_max_total_connections < 1
            or sse_max_replay_events < 1
        ):
            raise ValueError("invalid_sse_limits")
        reverse_geocode_requests_per_minute = int(
            os.getenv(
                "REVERSE_GEOCODE_REQUESTS_PER_MINUTE",
                str(cls.reverse_geocode_requests_per_minute),
            )
        )
        arcade_list_requests_per_minute = int(
            os.getenv(
                "ARCADE_LIST_REQUESTS_PER_MINUTE",
                str(cls.arcade_list_requests_per_minute),
            )
        )
        identity_requests_per_minute = int(
            os.getenv(
                "IDENTITY_REQUESTS_PER_MINUTE",
                str(cls.identity_requests_per_minute),
            )
        )
        session_api_requests_per_minute = int(
            os.getenv(
                "SESSION_API_REQUESTS_PER_MINUTE",
                str(cls.session_api_requests_per_minute),
            )
        )
        max_request_body_bytes = int(
            os.getenv("MAX_REQUEST_BODY_BYTES", str(cls.max_request_body_bytes))
        )
        image_max_count = int(
            os.getenv("IMAGE_MAX_COUNT", str(cls.image_max_count))
        )
        image_max_bytes = int(
            os.getenv("IMAGE_MAX_BYTES", str(cls.image_max_bytes))
        )
        image_max_total_bytes = int(
            os.getenv("IMAGE_MAX_TOTAL_BYTES", str(cls.image_max_total_bytes))
        )
        chat_max_request_body_bytes = _env_optional_positive_int(
            "CHAT_MAX_REQUEST_BODY_BYTES", cls.chat_max_request_body_bytes
        )
        if (
            reverse_geocode_requests_per_minute < 1
            or arcade_list_requests_per_minute < 1
            or identity_requests_per_minute < 1
            or session_api_requests_per_minute < 1
            or max_request_body_bytes < 1024
        ):
            raise ValueError("invalid_api_rate_or_body_limits")
        if (
            not (1 <= image_max_count <= HARD_MAX_IMAGE_COUNT)
            or not (1024 <= image_max_bytes <= HARD_MAX_IMAGE_BYTES)
            or not (image_max_bytes <= image_max_total_bytes <= HARD_MAX_IMAGE_TOTAL_BYTES)
        ):
            raise ValueError("invalid_image_limits")
        if chat_max_request_body_bytes is not None and chat_max_request_body_bytes < 1024:
            raise ValueError("invalid_chat_max_request_body_bytes")
        public_site_url = _parse_public_site_url(
            os.getenv("PUBLIC_SITE_URL", cls.public_site_url)
        )
        public_api_enabled = _env_bool("PUBLIC_API_ENABLED", cls.public_api_enabled)
        public_api_principal_pepper = os.getenv(
            "PUBLIC_API_PRINCIPAL_PEPPER", cls.public_api_principal_pepper
        ).strip()
        public_api_requests_per_minute = int(
            os.getenv(
                "PUBLIC_API_REQUESTS_PER_MINUTE",
                str(cls.public_api_requests_per_minute),
            )
        )
        public_api_max_streams_per_principal = int(
            os.getenv(
                "PUBLIC_API_MAX_STREAMS_PER_PRINCIPAL",
                str(cls.public_api_max_streams_per_principal),
            )
        )
        public_api_max_streams_per_ip = int(
            os.getenv(
                "PUBLIC_API_MAX_STREAMS_PER_IP",
                str(cls.public_api_max_streams_per_ip),
            )
        )
        public_api_sync_timeout_seconds = float(
            os.getenv(
                "PUBLIC_API_SYNC_TIMEOUT_SECONDS",
                str(cls.public_api_sync_timeout_seconds),
            )
        )
        public_api_preflight_timeout_seconds = float(
            os.getenv(
                "PUBLIC_API_PREFLIGHT_TIMEOUT_SECONDS",
                str(cls.public_api_preflight_timeout_seconds),
            )
        )
        public_api_preflight_cache_seconds = float(
            os.getenv(
                "PUBLIC_API_PREFLIGHT_CACHE_SECONDS",
                str(cls.public_api_preflight_cache_seconds),
            )
        )
        if (
            public_api_requests_per_minute < 1
            or public_api_max_streams_per_principal < 1
            or public_api_max_streams_per_ip < 1
            or not math.isfinite(public_api_sync_timeout_seconds)
            or public_api_sync_timeout_seconds <= 0
            or not math.isfinite(public_api_preflight_timeout_seconds)
            or public_api_preflight_timeout_seconds <= 0
            or not math.isfinite(public_api_preflight_cache_seconds)
            or public_api_preflight_cache_seconds < 0
        ):
            raise ValueError("invalid_public_api_limits")
        agent_worker_max_steps = int(
            os.getenv("AGENT_WORKER_MAX_STEPS", str(cls.agent_worker_max_steps))
        )
        if agent_worker_max_steps < 1:
            raise ValueError("invalid_agent_worker_max_steps")
        agent_step_timeout_seconds = _env_optional_positive_float(
            "AGENT_STEP_TIMEOUT_SECONDS", cls.agent_step_timeout_seconds
        )
        agent_max_consecutive_same_tool_calls = int(
            os.getenv(
                "AGENT_MAX_CONSECUTIVE_SAME_TOOL_CALLS",
                str(cls.agent_max_consecutive_same_tool_calls),
            )
        )
        if agent_max_consecutive_same_tool_calls < 1:
            raise ValueError("invalid_agent_max_consecutive_same_tool_calls")
        llm_context_window_tokens = _env_optional_positive_int(
            "LLM_CONTEXT_WINDOW_TOKENS", cls.llm_context_window_tokens
        )
        agent_compaction_threshold = float(
            os.getenv("AGENT_COMPACTION_THRESHOLD", str(cls.agent_compaction_threshold))
        )
        if not math.isfinite(agent_compaction_threshold) or not (0.0 < agent_compaction_threshold <= 1.0):
            raise ValueError("invalid_agent_compaction_threshold")
        agent_context_window = _env_optional_positive_int(
            "AGENT_CONTEXT_WINDOW", cls.agent_context_window
        )
        client_checkpoint_ttl_seconds = float(
            os.getenv(
                "CLIENT_CHECKPOINT_TTL_SECONDS",
                str(cls.client_checkpoint_ttl_seconds),
            )
        )
        if not math.isfinite(client_checkpoint_ttl_seconds) or client_checkpoint_ttl_seconds <= 0:
            raise ValueError("invalid_client_checkpoint_ttl_seconds")
        client_checkpoint_max_bytes = int(
            os.getenv(
                "CLIENT_CHECKPOINT_MAX_BYTES",
                str(cls.client_checkpoint_max_bytes),
            )
        )
        if client_checkpoint_max_bytes < 1024:
            raise ValueError("invalid_client_checkpoint_max_bytes")
        client_snapshot_max_bytes = int(
            os.getenv(
                "CLIENT_SNAPSHOT_MAX_BYTES",
                str(cls.client_snapshot_max_bytes),
            )
        )
        if client_snapshot_max_bytes < 1024:
            raise ValueError("invalid_client_snapshot_max_bytes")
        client_snapshot_max_turns = int(
            os.getenv(
                "CLIENT_SNAPSHOT_MAX_TURNS",
                str(cls.client_snapshot_max_turns),
            )
        )
        if client_snapshot_max_turns < 1:
            raise ValueError("invalid_client_snapshot_max_turns")
        return cls(
            app_name=os.getenv("APP_NAME", cls.app_name),
            app_version=os.getenv("APP_VERSION", cls.app_version),
            env=os.getenv("APP_ENV", cls.env),
            log_level=os.getenv("LOG_LEVEL", cls.log_level),
            host=os.getenv("HOST", cls.host),
            port=int(os.getenv("PORT", str(cls.port))),
            cors_allow_origins=os.getenv("CORS_ALLOW_ORIGINS", cls.cors_allow_origins),
            arcade_data_source=arcade_data_source,  # type: ignore[arg-type]
            data_jsonl_path=_resolve_path(
                (os.getenv("ARCADE_DATA_JSONL") or "").strip() or str(cls.data_jsonl_path)
            ),
            session_storage=_choice(
                "SESSION_STORAGE",
                cls.session_storage,
                {"auto", "client", "memory", "supabase"},
            ),  # type: ignore[arg-type]
            client_checkpoint_ttl_seconds=client_checkpoint_ttl_seconds,
            client_checkpoint_max_bytes=client_checkpoint_max_bytes,
            client_snapshot_max_bytes=client_snapshot_max_bytes,
            client_snapshot_max_turns=client_snapshot_max_turns,
            supabase_url=os.getenv("SUPABASE_URL", cls.supabase_url).strip(),
            supabase_anon_key=os.getenv("SUPABASE_ANON_KEY", cls.supabase_anon_key).strip(),
            supabase_service_role_key=os.getenv(
                "SUPABASE_SERVICE_ROLE_KEY", cls.supabase_service_role_key
            ).strip(),
            supabase_timeout_seconds=supabase_timeout_seconds,
            supabase_region_cache_ttl_seconds=supabase_region_cache_ttl_seconds,
            supabase_region_cache_stale_seconds=supabase_region_cache_stale_seconds,
            supabase_shop_list_cache_ttl_seconds=supabase_shop_list_cache_ttl_seconds,
            supabase_shop_detail_cache_ttl_seconds=supabase_shop_detail_cache_ttl_seconds,
            supabase_shop_cache_stale_seconds=supabase_shop_cache_stale_seconds,
            replay_buffer_size=int(os.getenv("REPLAY_BUFFER_SIZE", str(cls.replay_buffer_size))),
            sse_keepalive_seconds=float(
                os.getenv("SSE_KEEPALIVE_SECONDS", str(cls.sse_keepalive_seconds))
            ),
            sse_max_duration_seconds=sse_max_duration_seconds,
            sse_max_connections_per_client=sse_max_connections_per_client,
            sse_max_connections_per_ip=sse_max_connections_per_ip,
            sse_max_total_connections=sse_max_total_connections,
            sse_max_replay_events=sse_max_replay_events,
            session_token_secret=os.getenv("SESSION_TOKEN_SECRET", cls.session_token_secret).strip(),
            internal_health_token=os.getenv("INTERNAL_HEALTH_TOKEN", cls.internal_health_token).strip(),
            enable_api_docs=enable_api_docs,
            public_site_url=public_site_url,
            public_api_enabled=public_api_enabled,
            public_api_principal_pepper=public_api_principal_pepper,
            public_api_requests_per_minute=public_api_requests_per_minute,
            public_api_max_streams_per_principal=public_api_max_streams_per_principal,
            public_api_max_streams_per_ip=public_api_max_streams_per_ip,
            public_api_sync_timeout_seconds=public_api_sync_timeout_seconds,
            public_api_preflight_timeout_seconds=public_api_preflight_timeout_seconds,
            public_api_preflight_cache_seconds=public_api_preflight_cache_seconds,
            reverse_geocode_requests_per_minute=reverse_geocode_requests_per_minute,
            arcade_list_requests_per_minute=arcade_list_requests_per_minute,
            identity_requests_per_minute=identity_requests_per_minute,
            session_api_requests_per_minute=session_api_requests_per_minute,
            max_request_body_bytes=max_request_body_bytes,
            image_max_count=image_max_count,
            image_max_bytes=image_max_bytes,
            image_max_total_bytes=image_max_total_bytes,
            chat_max_request_body_bytes=chat_max_request_body_bytes,
            enable_provider_fallback=_env_bool(
                "ENABLE_PROVIDER_FALLBACK", cls.enable_provider_fallback
            ),
            llm_api_key=os.getenv("LLM_API_KEY", cls.llm_api_key),
            llm_base_url=llm_base_url,
            llm_model=os.getenv("LLM_MODEL", cls.llm_model),
            llm_timeout_seconds=float(
                os.getenv("LLM_TIMEOUT_SECONDS", str(cls.llm_timeout_seconds))
            ),
            llm_temperature=float(
                os.getenv("LLM_TEMPERATURE", str(cls.llm_temperature))
            ),
            llm_max_tokens=int(
                os.getenv("LLM_MAX_TOKENS", str(cls.llm_max_tokens))
            ),
            llm_context_window_tokens=llm_context_window_tokens,
            llm_stream=_env_bool("LLM_STREAM", cls.llm_stream),
            asr_enabled=_env_bool("ASR_ENABLED", cls.asr_enabled),
            asr_api_key=asr_api_key,
            asr_base_url=asr_base_url,
            asr_timeout_seconds=asr_timeout_seconds,
            asr_max_audio_bytes=asr_max_audio_bytes,
            asr_max_duration_seconds=asr_max_duration_seconds,
            asr_requests_per_minute=asr_requests_per_minute,
            web_fetch_enabled=_env_bool("WEB_FETCH_ENABLED", cls.web_fetch_enabled),
            web_fetch_api_key=web_fetch_api_key,
            web_fetch_base_url=web_fetch_base_url,
            web_fetch_timeout_seconds=web_fetch_timeout_seconds,
            web_fetch_max_content_chars=web_fetch_max_content_chars,
            web_fetch_max_title_chars=web_fetch_max_title_chars,
            web_fetch_max_response_bytes=web_fetch_max_response_bytes,
            web_fetch_requests_per_minute=web_fetch_requests_per_minute,
            web_fetch_max_calls_per_run=web_fetch_max_calls_per_run,
            web_search_enabled=_env_bool("WEB_SEARCH_ENABLED", cls.web_search_enabled),
            web_search_api_key=web_search_api_key,
            web_search_base_url=web_search_base_url,
            web_search_timeout_seconds=web_search_timeout_seconds,
            web_search_default_count=web_search_default_count,
            web_search_max_count=web_search_max_count,
            web_search_max_summary_chars=web_search_max_summary_chars,
            web_search_max_response_bytes=web_search_max_response_bytes,
            web_search_requests_per_minute=web_search_requests_per_minute,
            web_search_max_calls_per_run=web_search_max_calls_per_run,
            agent_worker_max_steps=agent_worker_max_steps,
            agent_step_timeout_seconds=agent_step_timeout_seconds,
            agent_max_consecutive_same_tool_calls=agent_max_consecutive_same_tool_calls,
            agent_compaction_threshold=agent_compaction_threshold,
            agent_context_window=agent_context_window,
            agent_provider_profiles_file=_resolve_path(
                os.getenv(
                    "AGENT_PROVIDER_PROFILES_FILE",
                    str(cls.agent_provider_profiles_file),
                )
            ),
            agent_provider_profile=os.getenv(
                "AGENT_PROVIDER_PROFILE",
                cls.agent_provider_profile,
            ),
            agent_plugins_file=_resolve_path(
                os.getenv("AGENT_PLUGINS_FILE", str(cls.agent_plugins_file))
            ),
            mcp_default_timeout_seconds=float(
                os.getenv("MCP_DEFAULT_TIMEOUT_SECONDS", str(cls.mcp_default_timeout_seconds))
            ),
            mcp_allow_untrusted_stdio=_env_bool(
                "MCP_ALLOW_UNTRUSTED_STDIO", cls.mcp_allow_untrusted_stdio
            ),
            amap_api_key=os.getenv("AMAP_API_KEY", cls.amap_api_key),
            amap_base_url=os.getenv("AMAP_BASE_URL", cls.amap_base_url),
            amap_timeout_seconds=float(
                os.getenv("AMAP_TIMEOUT_SECONDS", str(cls.amap_timeout_seconds))
            ),
            amap_max_qps=float(os.getenv("AMAP_MAX_QPS", str(cls.amap_max_qps))),
            amap_max_queue_size=int(
                os.getenv("AMAP_MAX_QUEUE_SIZE", str(cls.amap_max_queue_size))
            ),
            amap_max_wait_seconds=float(
                os.getenv("AMAP_MAX_WAIT_SECONDS", str(cls.amap_max_wait_seconds))
            ),
            global_route_provider=_choice(
                "GLOBAL_ROUTE_PROVIDER",
                cls.global_route_provider,
                {"auto", "tomtom", "geoapify"},
            ),
            global_reverse_geocoder=_choice(
                "GLOBAL_REVERSE_GEOCODER",
                cls.global_reverse_geocoder,
                {"auto", "tomtom", "geoapify"},
            ),
            global_place_geocoder=_choice(
                "GLOBAL_PLACE_GEOCODER",
                cls.global_place_geocoder,
                {"auto", "geoapify", "tomtom"},
            ),
            tomtom_api_key=os.getenv("TOMTOM_API_KEY", cls.tomtom_api_key).strip(),
            tomtom_base_url=os.getenv("TOMTOM_BASE_URL", cls.tomtom_base_url).strip(),
            geoapify_api_key=os.getenv("GEOAPIFY_API_KEY", cls.geoapify_api_key).strip(),
            geoapify_base_url=os.getenv("GEOAPIFY_BASE_URL", cls.geoapify_base_url).strip(),
            global_map_timeout_seconds=float(
                os.getenv("GLOBAL_MAP_TIMEOUT_SECONDS", str(cls.global_map_timeout_seconds))
            ),
            reverse_geocode_cache_seconds=float(
                os.getenv(
                    "REVERSE_GEOCODE_CACHE_SECONDS",
                    str(cls.reverse_geocode_cache_seconds),
                )
            ),
            reverse_geocode_grid_degrees=float(
                os.getenv(
                    "REVERSE_GEOCODE_GRID_DEGREES",
                    str(cls.reverse_geocode_grid_degrees),
                )
            ),
            arcade_geo_cache_path=_resolve_project_path(
                os.getenv("ARCADE_GEO_CACHE_PATH", str(cls.arcade_geo_cache_path))
            ),
            arcade_geo_sync_limit=int(
                os.getenv("ARCADE_GEO_SYNC_LIMIT", str(cls.arcade_geo_sync_limit))
            ),
            arcade_geo_max_workers=int(
                os.getenv("ARCADE_GEO_MAX_WORKERS", str(cls.arcade_geo_max_workers))
            ),
            arcade_geo_request_timeout_seconds=float(
                os.getenv(
                    "ARCADE_GEO_REQUEST_TIMEOUT_SECONDS",
                    str(cls.arcade_geo_request_timeout_seconds),
                )
            ),
        )
