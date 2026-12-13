"""Configuration: environment parsing, mode resolution, secret hygiene."""

from __future__ import annotations

import pytest

from music_hub.config import Config
from music_hub.errors import ConfigError

from .conftest import make_env


def test_defaults_with_only_a_token(tmp_path):
    config = Config.from_env(make_env(tmp_path, PLAYBACK_MODE="auto"))
    assert config.bot_token
    assert config.resolved_mode() == "audio"
    assert config.default_volume == 100
    assert config.max_queue_size == 50
    assert config.voice_chat_credentials_present is False
    assert config.missing_voice_chat_env() == ["API_ID", "API_HASH", "SESSION_STRING"]


def test_auto_mode_prefers_voice_chat_when_credentials_exist(tmp_path):
    config = Config.from_env(
        make_env(
            tmp_path,
            PLAYBACK_MODE="auto",
            API_ID="12345",
            API_HASH="abc123",
            SESSION_STRING="session",
        )
    )
    assert config.resolved_mode() == "voice_chat"
    assert config.voice_chat_credentials_present is True
    assert config.missing_voice_chat_env() == []


def test_explicit_audio_mode_ignores_credentials(tmp_path):
    config = Config.from_env(
        make_env(
            tmp_path,
            PLAYBACK_MODE="audio",
            API_ID="12345",
            API_HASH="abc123",
            SESSION_STRING="session",
        )
    )
    assert config.resolved_mode() == "audio"


def test_unknown_playback_mode_is_rejected(tmp_path):
    with pytest.raises(ConfigError):
        Config.from_env(make_env(tmp_path, PLAYBACK_MODE="karaoke"))


def test_invalid_api_id_is_rejected(tmp_path):
    with pytest.raises(ConfigError):
        Config.from_env(make_env(tmp_path, API_ID="not-a-number"))


def test_unknown_search_provider_is_rejected(tmp_path):
    with pytest.raises(ConfigError):
        Config.from_env(make_env(tmp_path, SEARCH_PROVIDERS="youtube,spotify"))


def test_volume_and_queue_are_clamped(tmp_path):
    config = Config.from_env(
        make_env(tmp_path, DEFAULT_VOLUME="500", MAX_QUEUE_SIZE="9999")
    )
    assert config.default_volume == 200
    assert config.max_queue_size == 500


def test_port_defaults_to_3000_and_reads_env(tmp_path):
    assert Config.from_env(make_env(tmp_path)).port == 3000
    assert Config.from_env(make_env(tmp_path, PORT="8080")).port == 8080


def test_no_secret_is_hardcoded_in_source():
    """A missing token must stay missing — never fall back to a literal."""
    config = Config.from_env({"PLAYBACK_MODE": "audio"})
    assert config.bot_token is None
    assert config.bot_configured is False
