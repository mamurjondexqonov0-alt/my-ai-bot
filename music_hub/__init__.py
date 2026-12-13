"""MUSIC HUB — a Telegram group music player bot.

The package is split into small, testable layers:

* :mod:`music_hub.config`   — environment configuration (no secrets in code)
* :mod:`music_hub.db`       — SQLite persistence (aiosqlite)
* :mod:`music_hub.sources`  — free audio search providers
* :mod:`music_hub.player`   — per-chat queue/state machine + playback backends
* :mod:`music_hub.bot`      — aiogram handlers and inline keyboards
* :mod:`music_hub.web`      — health/status HTTP service for hosting
"""

__version__ = "1.0.0"
__all__ = ["__version__"]
