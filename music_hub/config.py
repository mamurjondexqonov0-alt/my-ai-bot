"""Environment driven configuration.

Rules enforced here:

* Secrets (bot token, API hash, session string) only ever come from the
  environment — nothing is read from a file committed to git.
* ``PLAYBACK_MODE`` selects the audio pipeline. ``voice_chat`` requires an
  MTProto user session because the Telegram Bot API cannot join a group voice
  chat; ``audio`` posts real audio files through the Bot API and needs no
  user account.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConfigError

PLAYBACK_MODES = ("auto", "audio", "voice_chat")
DEFAULT_SEARCH_PROVIDERS = ("youtube", "itunes")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        parsed = int(raw)
    except ValueError as exc:  # pragma: no cover - guarded by tests
        raise ConfigError(f"{name} must be an integer") from exc
    return max(minimum, min(maximum, parsed))


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class Config:
    """Immutable runtime configuration built from environment variables."""

    bot_token: str | None = None
    database_path: Path = Path("data/music_hub.sqlite3")
    download_dir: Path = Path("data/downloads")
    log_level: str = "INFO"
    playback_mode: str = "auto"
    auto_advance: bool = True
    default_volume: int = 100
    max_queue_size: int = 50
    max_track_seconds: int = 900
    search_providers: tuple[str, ...] = DEFAULT_SEARCH_PROVIDERS
    request_timeout: float = 30.0
    port: int = 3000
    web_host: str = "0.0.0.0"
    api_id: int | None = None
    api_hash: str | None = None
    session_string: str | None = None
    public_base_url: str | None = None

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "Config":
        """Build a config from ``environ`` (defaults to ``os.environ``)."""
        if environ is not None:  # allows deterministic tests
            previous = dict(os.environ)
            os.environ.clear()
            os.environ.update(environ)
            try:
                return cls._from_process_env()
            finally:
                os.environ.clear()
                os.environ.update(previous)
        return cls._from_process_env()

    @classmethod
    def _from_process_env(cls) -> "Config":
        mode = (_env("PLAYBACK_MODE", "auto") or "auto").lower()
        if mode not in PLAYBACK_MODES:
            raise ConfigError(
                f"PLAYBACK_MODE must be one of {', '.join(PLAYBACK_MODES)}",
            )

        providers_raw = _env("SEARCH_PROVIDERS")
        providers = (
            tuple(p.strip().lower() for p in providers_raw.split(",") if p.strip())
            if providers_raw
            else DEFAULT_SEARCH_PROVIDERS
        )
        unknown = [p for p in providers if p not in {"youtube", "itunes"}]
        if unknown:
            raise ConfigError(f"Unknown SEARCH_PROVIDERS entries: {', '.join(unknown)}")

        api_id_raw = _env("API_ID")
        api_id: int | None = None
        if api_id_raw:
            try:
                api_id = int(api_id_raw)
            except ValueError as exc:
                raise ConfigError("API_ID must be an integer") from exc

        return cls(
            bot_token=_env("BOT_TOKEN") or _env("TELEGRAM_BOT_TOKEN"),
            database_path=Path(_env("DATABASE_PATH", "data/music_hub.sqlite3") or ""),
            download_dir=Path(_env("DOWNLOAD_DIR", "data/downloads") or ""),
            log_level=(_env("LOG_LEVEL", "INFO") or "INFO").upper(),
            playback_mode=mode,
            auto_advance=_env_bool("AUTO_ADVANCE", True),
            default_volume=_env_int("DEFAULT_VOLUME", 100, minimum=1, maximum=200),
            max_queue_size=_env_int("MAX_QUEUE_SIZE", 50, minimum=1, maximum=500),
            max_track_seconds=_env_int("MAX_TRACK_SECONDS", 900, minimum=15, maximum=7200),
            search_providers=providers,
            request_timeout=float(_env("REQUEST_TIMEOUT", "30") or "30"),
            port=_env_int("PORT", 3000, minimum=1, maximum=65535),
            web_host=_env("WEB_HOST", "0.0.0.0") or "0.0.0.0",
            api_id=api_id,
            api_hash=_env("API_HASH"),
            session_string=_env("SESSION_STRING"),
            public_base_url=_env("PUBLIC_BASE_URL"),
        )

    # ------------------------------------------------------------------ helpers
    @property
    def voice_chat_credentials_present(self) -> bool:
        return bool(self.api_id and self.api_hash and self.session_string)

    @property
    def bot_configured(self) -> bool:
        return bool(self.bot_token)

    def resolved_mode(self) -> str:
        """Collapse ``auto`` into the mode the process will actually use."""
        if self.playback_mode != "auto":
            return self.playback_mode
        return "voice_chat" if self.voice_chat_credentials_present else "audio"

    def missing_voice_chat_env(self) -> list[str]:
        missing: list[str] = []
        if not self.api_id:
            missing.append("API_ID")
        if not self.api_hash:
            missing.append("API_HASH")
        if not self.session_string:
            missing.append("SESSION_STRING")
        return missing

    def ensure_directories(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.download_dir.mkdir(parents=True, exist_ok=True)
