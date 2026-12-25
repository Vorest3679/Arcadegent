"""Unit tests for environment-driven settings."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import Settings


def test_settings_reads_env_overrides(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_MODEL", "gpt-test")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "9")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.4")
    monkeypatch.setenv("LLM_MAX_TOKENS", "321")
    monkeypatch.setenv("AGENT_WORKER_MAX_STEPS", "7")
    monkeypatch.setenv("AGENT_CONTEXT_WINDOW", "18")
    monkeypatch.setenv("AGENT_PROVIDER_PROFILES_FILE", "custom/provider_profiles.yaml")
    monkeypatch.setenv("AGENT_PROVIDER_PROFILE", "rule_based")
    monkeypatch.setenv("MCP_DEFAULT_TIMEOUT_SECONDS", "15")
    monkeypatch.setenv("AMAP_API_KEY", "amap-key")
    monkeypatch.setenv("AMAP_BASE_URL", "https://restapi.amap.com")
    monkeypatch.setenv("AMAP_TIMEOUT_SECONDS", "6")
    monkeypatch.setenv("ARCADE_DATA_SOURCE", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon-key")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-key")
    monkeypatch.setenv("SUPABASE_TIMEOUT_SECONDS", "11")

    settings = Settings.from_env()

    assert settings.llm_api_key == "test-key"
    assert settings.llm_base_url == "https://api.example.com/v1"
    assert settings.llm_model == "gpt-test"
    assert settings.llm_timeout_seconds == 9
    assert settings.llm_temperature == 0.4
    assert settings.llm_max_tokens == 321
    assert settings.agent_worker_max_steps == 7
    assert settings.agent_context_window == 18
    assert settings.agent_provider_profiles_file == Path("custom/provider_profiles.yaml")
    assert settings.agent_provider_profile == "rule_based"
    assert settings.mcp_default_timeout_seconds == 15
    assert settings.amap_api_key == "amap-key"
    assert settings.amap_base_url == "https://restapi.amap.com"
    assert settings.amap_timeout_seconds == 6
    assert settings.arcade_data_source == "supabase"
    assert settings.supabase_url == "https://example.supabase.co"
    assert settings.supabase_anon_key == "anon-key"
    assert settings.supabase_service_role_key == "service-key"
    assert settings.supabase_timeout_seconds == 11


def test_settings_default_llm_targets_deepseek() -> None:
    defaults = Settings()

    assert defaults.llm_base_url == "https://api.deepseek.com"
    assert defaults.llm_model == "deepseek-flash"
    assert defaults.llm_max_tokens == 32768
    assert defaults.llm_context_window_tokens is None
    assert defaults.agent_worker_max_steps == 64
    assert defaults.agent_step_timeout_seconds == 180.0
    assert defaults.agent_max_consecutive_same_tool_calls == 5
    assert defaults.agent_compaction_threshold == 0.85
    assert defaults.agent_context_window is None


def test_settings_runtime_limits_and_compaction_env_overrides(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_WORKER_MAX_STEPS", "32")
    monkeypatch.setenv("AGENT_STEP_TIMEOUT_SECONDS", "90")
    monkeypatch.setenv("AGENT_MAX_CONSECUTIVE_SAME_TOOL_CALLS", "6")
    monkeypatch.setenv("LLM_CONTEXT_WINDOW_TOKENS", "65536")
    monkeypatch.setenv("AGENT_COMPACTION_THRESHOLD", "0.8")
    monkeypatch.setenv("AGENT_CONTEXT_WINDOW", "none")

    settings = Settings.from_env()

    assert settings.agent_worker_max_steps == 32
    assert settings.agent_step_timeout_seconds == 90.0
    assert settings.agent_max_consecutive_same_tool_calls == 6
    assert settings.llm_context_window_tokens == 65536
    assert settings.agent_compaction_threshold == 0.8
    assert settings.agent_context_window is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AGENT_WORKER_MAX_STEPS", "0"),
        ("AGENT_WORKER_MAX_STEPS", "-1"),
        ("AGENT_STEP_TIMEOUT_SECONDS", "-5"),
        ("AGENT_STEP_TIMEOUT_SECONDS", "nan"),
        ("AGENT_MAX_CONSECUTIVE_SAME_TOOL_CALLS", "0"),
        ("AGENT_COMPACTION_THRESHOLD", "0"),
        ("AGENT_COMPACTION_THRESHOLD", "1.2"),
        ("LLM_CONTEXT_WINDOW_TOKENS", "-100"),
    ],
)
def test_settings_rejects_invalid_runtime_limit_and_compaction_values(monkeypatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=f"invalid_{name.lower()}"):
        Settings.from_env()


def test_settings_reuses_deepseek_chat_key_for_asr(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "deepseek-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("ASR_API_KEY", "")
    monkeypatch.setenv("ASR_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("ASR_TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("ASR_MAX_AUDIO_BYTES", "4096")
    monkeypatch.setenv("ASR_MAX_DURATION_SECONDS", "90")
    monkeypatch.setenv("ASR_REQUESTS_PER_MINUTE", "3")

    settings = Settings.from_env()

    assert settings.asr_api_key == "deepseek-key"
    assert settings.asr_base_url == "https://api.deepseek.com"
    assert settings.asr_timeout_seconds == 45
    assert settings.asr_max_audio_bytes == 4096
    assert settings.asr_max_duration_seconds == 90
    assert settings.asr_requests_per_minute == 3


@pytest.mark.parametrize(
    ("llm_key", "llm_base_url", "asr_base_url"),
    [
        ("openai-key", "https://api.openai.com/v1", None),
        ("deepseek-key", "https://api.deepseek.com", "https://asr-proxy.example.com"),
        ("not-a-deepseek-key", "https://api.deepseek.com.evil.example", "https://api.deepseek.com"),
        ("deepseek-key", "https://api.deepseek.com", "http://api.deepseek.com"),
        ("not-a-deepseek-key", r"https://evil.example\.deepseek.com", "https://api.deepseek.com"),
    ],
    ids=["non-deepseek", "custom-asr-host", "lookalike-host", "requires-https", "backslash-host"],
)
def test_settings_does_not_reuse_llm_key_for_asr_when_host_mismatches(
    monkeypatch, llm_key: str, llm_base_url: str, asr_base_url: str | None
) -> None:
    monkeypatch.setenv("LLM_API_KEY", llm_key)
    monkeypatch.setenv("LLM_BASE_URL", llm_base_url)
    monkeypatch.setenv("ASR_API_KEY", "")
    if asr_base_url is not None:
        monkeypatch.setenv("ASR_BASE_URL", asr_base_url)

    assert Settings.from_env().asr_api_key == ""


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ASR_REQUESTS_PER_MINUTE", "0"),
        ("ASR_MAX_AUDIO_BYTES", "0"),
        ("ASR_MAX_DURATION_SECONDS", "0"),
        ("ASR_MAX_DURATION_SECONDS", "nan"),
        ("ASR_TIMEOUT_SECONDS", "0"),
        ("ASR_TIMEOUT_SECONDS", "nan"),
    ],
)
def test_settings_rejects_invalid_asr_limits(monkeypatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=f"invalid_{name.lower()}"):
        Settings.from_env()


def test_settings_prefers_explicit_asr_key(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "deepseek-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("ASR_API_KEY", "dedicated-asr-key")
    monkeypatch.setenv("ASR_ENABLED", "false")

    settings = Settings.from_env()

    assert settings.asr_api_key == "dedicated-asr-key"
    assert settings.asr_enabled is False


def test_settings_rejects_unknown_arcade_data_source(monkeypatch) -> None:
    monkeypatch.setenv("ARCADE_DATA_SOURCE", "sqlite")

    with pytest.raises(ValueError, match="invalid_arcade_data_source:sqlite"):
        Settings.from_env()


def test_settings_defaults_to_public_dataset_and_client_session_storage(monkeypatch) -> None:
    monkeypatch.delenv("ARCADE_DATA_JSONL", raising=False)
    monkeypatch.delenv("SESSION_STORAGE", raising=False)

    defaults = Settings()
    assert defaults.data_jsonl_path == Path("datasets/arcades/arcades.jsonl")
    assert defaults.session_storage == "client"

    monkeypatch.setenv("SESSION_STORAGE", "memory")
    assert Settings.from_env().session_storage == "memory"

    monkeypatch.setenv("SESSION_STORAGE", "redis")
    with pytest.raises(ValueError, match="invalid_session_storage:redis"):
        Settings.from_env()


def test_container_session_storage_modes(tmp_path: Path) -> None:
    import json
    from app.agent.plugins import CoreConfig
    from app.core.container import build_container
    from app.domain.arcade.plugin import ArcadeConfig
    from app.infra.db.local import InMemorySessionStateRepository, RunScopedSessionStore
    from app.infra.db.online import SupabaseSessionStateRepository

    data_path = tmp_path / "shops.jsonl"
    data_path.write_text(
        json.dumps({"source": "bemanicn", "id": 1, "name": "Alpha"}) + "\n",
        encoding="utf-8",
    )
    mcp_dir = tmp_path / "mcp_empty"
    mcp_dir.mkdir(exist_ok=True)
    plugins = {"core": CoreConfig(), "arcade": ArcadeConfig(mcp_servers_dir=mcp_dir)}

    auto_client = build_container(
        Settings(
            data_jsonl_path=data_path,
            arcade_geo_cache_path=tmp_path / "geo1.json",
            session_storage="auto",
            supabase_url="",
            supabase_service_role_key="",
        ),
        plugin_configs=plugins,
    )
    assert isinstance(auto_client.session_store, RunScopedSessionStore)
    assert auto_client.session_storage_backend == "client"

    explicit_client = build_container(
        Settings(
            data_jsonl_path=data_path,
            arcade_geo_cache_path=tmp_path / "geo1b.json",
            session_storage="client",
            supabase_url="https://example.supabase.co",
            supabase_service_role_key="service-role-key",
        ),
        plugin_configs=plugins,
    )
    assert isinstance(explicit_client.session_store, RunScopedSessionStore)
    assert explicit_client.session_storage_backend == "client"

    auto_with_supa = build_container(
        Settings(
            data_jsonl_path=data_path,
            arcade_geo_cache_path=tmp_path / "geo2.json",
            session_storage="auto",
            supabase_url="https://example.supabase.co",
            supabase_service_role_key="service-role-key",
        ),
        plugin_configs=plugins,
    )
    assert isinstance(auto_with_supa.session_store, RunScopedSessionStore)
    assert auto_with_supa.session_storage_backend == "client"

    explicit_supa = build_container(
        Settings(
            data_jsonl_path=data_path,
            arcade_geo_cache_path=tmp_path / "geo2b.json",
            session_storage="supabase",
            supabase_url="https://example.supabase.co",
            supabase_service_role_key="service-role-key",
        ),
        plugin_configs=plugins,
    )
    assert isinstance(explicit_supa.session_store, SupabaseSessionStateRepository)
    assert explicit_supa.session_storage_backend == "supabase"

    explicit_mem = build_container(
        Settings(
            data_jsonl_path=data_path,
            arcade_geo_cache_path=tmp_path / "geo3.json",
            session_storage="memory",
            supabase_url="https://example.supabase.co",
            supabase_service_role_key="service-role-key",
        ),
        plugin_configs=plugins,
    )
    assert isinstance(explicit_mem.session_store, InMemorySessionStateRepository)

    with pytest.raises(ValueError, match="supabase_session_store_config_required"):
        build_container(
            Settings(
                data_jsonl_path=data_path,
                arcade_geo_cache_path=tmp_path / "geo4.json",
                session_storage="supabase",
                supabase_url="https://example.supabase.co",
                supabase_service_role_key="",
            ),
            plugin_configs=plugins,
        )


def test_in_memory_session_repository_lru_eviction() -> None:
    from app.agent.runtime.session_state import AgentSessionState
    from app.infra.db.local import InMemorySessionStateRepository

    with pytest.raises(ValueError, match="max_sessions"):
        InMemorySessionStateRepository(max_sessions=0)

    repo = InMemorySessionStateRepository(max_sessions=2)
    repo.save_session(AgentSessionState(session_id="s1", client_id="c1"))
    repo.save_session(AgentSessionState(session_id="s2", client_id="c1"))
    repo.set_session_pinned("s2", pinned=True, client_id="c1")

    assert repo.get_session("s1", client_id="c1") is not None

    repo.save_session(AgentSessionState(session_id="s3", client_id="c1"))
    assert repo.get_session("s2", client_id="c1") is None
    assert repo.get_session("s1", client_id="c1") is not None
    assert repo.get_session("s3", client_id="c1") is not None
    assert repo.health()["rows"] == 2
    assert repo.health()["max_sessions"] == 2

    repo.save_session(AgentSessionState(session_id="s2", client_id="c1"))
    summaries = {item.session_id: item for item in repo.list_session_summaries(client_id="c1")}
    assert summaries["s2"].pinned_at is None


def test_settings_reuses_deepseek_chat_key_for_web_fetch(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "deepseek-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("WEB_FETCH_API_KEY", "")
    monkeypatch.setenv("WEB_FETCH_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("WEB_FETCH_TIMEOUT_SECONDS", "11")
    monkeypatch.setenv("WEB_FETCH_MAX_CONTENT_CHARS", "9000")
    monkeypatch.delenv("WEB_FETCH_ENABLED", raising=False)

    settings = Settings.from_env()

    assert settings.web_fetch_api_key == "deepseek-key"
    assert settings.web_fetch_base_url == "https://api.deepseek.com"
    assert settings.web_fetch_timeout_seconds == 11
    assert settings.web_fetch_max_content_chars == 9000
    assert settings.web_fetch_enabled is True


@pytest.mark.parametrize(
    ("llm_key", "llm_base_url", "fetch_base_url"),
    [
        ("openai-key", "https://api.openai.com/v1", None),
        ("deepseek-key", "https://api.deepseek.com", "https://fetch-proxy.example.com"),
        ("not-a-deepseek-key", "https://api.deepseek.com.evil.example", "https://api.deepseek.com"),
        ("deepseek-key", "https://api.deepseek.com", "http://api.deepseek.com"),
        ("not-a-deepseek-key", r"https://evil.example\.deepseek.com", "https://api.deepseek.com"),
    ],
    ids=["non-deepseek", "custom-fetch-host", "lookalike-host", "requires-https", "backslash-host"],
)
def test_settings_does_not_reuse_llm_key_for_web_fetch_when_host_mismatches(
    monkeypatch, llm_key: str, llm_base_url: str, fetch_base_url: str | None
) -> None:
    monkeypatch.setenv("LLM_API_KEY", llm_key)
    monkeypatch.setenv("LLM_BASE_URL", llm_base_url)
    monkeypatch.setenv("WEB_FETCH_API_KEY", "")
    if fetch_base_url is not None:
        monkeypatch.setenv("WEB_FETCH_BASE_URL", fetch_base_url)

    assert Settings.from_env().web_fetch_api_key == ""


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WEB_FETCH_BASE_URL", ""),
        ("WEB_FETCH_BASE_URL", "ftp://api.deepseek.com"),
        ("WEB_FETCH_BASE_URL", "https://api.deepseek.com:abc"),
        ("WEB_FETCH_TIMEOUT_SECONDS", "0"),
        ("WEB_FETCH_TIMEOUT_SECONDS", "-1"),
        ("WEB_FETCH_TIMEOUT_SECONDS", "nan"),
        ("WEB_FETCH_MAX_CONTENT_CHARS", "0"),
        ("WEB_FETCH_MAX_CONTENT_CHARS", "-5"),
        ("WEB_FETCH_MAX_TITLE_CHARS", "0"),
        ("WEB_FETCH_MAX_RESPONSE_BYTES", "0"),
        ("WEB_FETCH_REQUESTS_PER_MINUTE", "0"),
        ("WEB_FETCH_MAX_CALLS_PER_RUN", "0"),
    ],
)
def test_settings_rejects_invalid_web_fetch_limits(monkeypatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=f"invalid_{name.lower()}"):
        Settings.from_env()


def test_settings_prefers_explicit_web_fetch_key_and_enabled_flag(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "deepseek-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("WEB_FETCH_API_KEY", "dedicated-fetch-key")
    monkeypatch.setenv("WEB_FETCH_ENABLED", "false")

    settings = Settings.from_env()

    assert settings.web_fetch_api_key == "dedicated-fetch-key"
    assert settings.web_fetch_enabled is False


def test_settings_reuses_deepseek_key_for_web_search_and_validates_limits(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "deepseek-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("WEB_FETCH_API_KEY", "")
    monkeypatch.setenv("WEB_FETCH_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "")
    monkeypatch.setenv("WEB_SEARCH_BASE_URL", "")
    monkeypatch.delenv("WEB_SEARCH_ENABLED", raising=False)

    settings = Settings.from_env()
    assert settings.web_search_enabled is True
    assert settings.web_search_api_key == "deepseek-key"
    assert settings.web_search_default_count == 10
    assert settings.web_search_max_count == 20

    # Custom non-DeepSeek search host must never inherit the DeepSeek chat key.
    monkeypatch.setenv("WEB_SEARCH_BASE_URL", "https://search-proxy.example.com")
    assert Settings.from_env().web_search_api_key == ""


@pytest.mark.parametrize(
    ("env", "error"),
    [
        ({"WEB_SEARCH_BASE_URL": "ftp://api.deepseek.com"}, "invalid_web_search_base_url"),
        ({"WEB_SEARCH_TIMEOUT_SECONDS": "0"}, "invalid_web_search_timeout_seconds"),
        ({"WEB_SEARCH_MAX_COUNT": "0"}, "invalid_web_search_max_count"),
        ({"WEB_SEARCH_MAX_COUNT": "51"}, "invalid_web_search_max_count"),
        ({"WEB_SEARCH_DEFAULT_COUNT": "0"}, "invalid_web_search_default_count"),
        (
            {"WEB_SEARCH_MAX_COUNT": "5", "WEB_SEARCH_DEFAULT_COUNT": "6"},
            "invalid_web_search_default_count",
        ),
        ({"WEB_SEARCH_MAX_SUMMARY_CHARS": "0"}, "invalid_web_search_max_summary_chars"),
        ({"WEB_SEARCH_MAX_RESPONSE_BYTES": "0"}, "invalid_web_search_max_response_bytes"),
        ({"WEB_SEARCH_REQUESTS_PER_MINUTE": "0"}, "invalid_web_search_requests_per_minute"),
        ({"WEB_SEARCH_MAX_CALLS_PER_RUN": "0"}, "invalid_web_search_max_calls_per_run"),
    ],
)
def test_settings_rejects_invalid_web_search_limits(
    monkeypatch, env: dict[str, str], error: str
) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    with pytest.raises(ValueError, match=error):
        Settings.from_env()
