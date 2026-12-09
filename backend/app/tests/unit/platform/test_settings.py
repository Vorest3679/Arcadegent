"""Unit tests for environment-driven settings."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import Settings


def test_settings_reads_llm_and_mcp_dir_env(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_MODEL", "gpt-test")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "9")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.4")
    monkeypatch.setenv("LLM_MAX_TOKENS", "321")
    monkeypatch.setenv("AGENT_MAX_STEPS", "7")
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
    assert settings.agent_max_steps == 7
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


def test_settings_does_not_forward_non_deepseek_key_to_asr(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "openai-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("ASR_API_KEY", "")

    settings = Settings.from_env()

    assert settings.asr_api_key == ""


def test_settings_does_not_reuse_deepseek_key_for_custom_asr_host(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "deepseek-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("ASR_API_KEY", "")
    monkeypatch.setenv("ASR_BASE_URL", "https://asr-proxy.example.com")

    settings = Settings.from_env()

    assert settings.asr_api_key == ""


def test_settings_does_not_treat_lookalike_host_as_deepseek(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "not-a-deepseek-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com.evil.example")
    monkeypatch.setenv("ASR_API_KEY", "")
    monkeypatch.setenv("ASR_BASE_URL", "https://api.deepseek.com")

    settings = Settings.from_env()

    assert settings.asr_api_key == ""


def test_settings_requires_https_for_key_reuse(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "deepseek-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("ASR_API_KEY", "")
    monkeypatch.setenv("ASR_BASE_URL", "http://api.deepseek.com")

    settings = Settings.from_env()

    assert settings.asr_api_key == ""


def test_settings_rejects_deepseek_host_with_backslash(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "not-a-deepseek-key")
    monkeypatch.setenv("LLM_BASE_URL", r"https://evil.example\.deepseek.com")
    monkeypatch.setenv("ASR_API_KEY", "")
    monkeypatch.setenv("ASR_BASE_URL", "https://api.deepseek.com")

    settings = Settings.from_env()

    assert settings.asr_api_key == ""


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


def test_settings_does_not_use_openai_env_names(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://openai.example.com/v1")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-openai")

    settings = Settings.from_env()

    assert settings.llm_api_key == ""
    assert settings.llm_base_url == "https://api.openai.com/v1"
    assert settings.llm_model == "gpt-4o-mini"


def test_settings_defaults_include_extended_agent_step_budget(monkeypatch) -> None:
    _ = monkeypatch
    assert Settings.agent_max_steps >= 8


def test_settings_rejects_unknown_arcade_data_source(monkeypatch) -> None:
    monkeypatch.setenv("ARCADE_DATA_SOURCE", "sqlite")

    with pytest.raises(ValueError, match="invalid_arcade_data_source:sqlite"):
        Settings.from_env()
