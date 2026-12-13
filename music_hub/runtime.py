"""Composition root: builds and owns every long-lived component."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from . import __version__
from .config import Config
from .db import Database
from .logging_setup import get_logger
from .player import AudioMessageBackend, PlaybackBackend, PlayerManager, VoiceChatBackend
from .sources import MediaDownloader, SourceChain, build_chain

log = get_logger(__name__)

VOICE_CHAT_REQUIREMENTS = ("API_ID", "API_HASH", "SESSION_STRING")
MAX_REPORTED_CHATS = 50


@dataclass
class Runtime:
    """Holds the wiring the bot, the web status page and the scripts share."""

    config: Config
    db: Database
    chain: SourceChain
    backend: PlaybackBackend
    manager: PlayerManager
    bot: Bot | None = None
    bot_username: str | None = None
    polling: bool = False
    started_at: float = field(default_factory=time.time)
    version: str = __version__

    @property
    def uptime_seconds(self) -> int:
        return max(0, int(time.time() - self.started_at))

    async def status_payload(self) -> dict[str, Any]:
        backend = await self.manager.backend_report()
        available = bool(backend.get("available"))
        transport = bool(backend.get("transport_controls"))
        stats = await self.db.stats()
        chats: list[dict[str, Any]] = []
        for settings in await self.db.list_chats():
            snapshot = await self.manager.snapshot(settings.chat_id)
            chats.append(
                {
                    "chat_id": settings.chat_id,
                    "title": settings.title,
                    "status": snapshot.status.value,
                    "current": (
                        snapshot.current.track.display if snapshot.current else None
                    ),
                    "queue_length": snapshot.queue_length,
                    "volume": snapshot.volume,
                }
            )
        return {
            "app": "MUSIC HUB",
            "version": self.version,
            "status": "ok",
            "uptime_seconds": self.uptime_seconds,
            "bot": {
                "configured": self.bot is not None,
                "username": self.bot_username,
                "polling": self.polling,
            },
            "playback": {
                "mode": self.config.resolved_mode(),
                "backend": backend.get("name"),
                "available": available,
                "transport_controls": transport,
                "reason": backend.get("reason"),
            },
            "voice_chat": {
                "supported": available and transport,
                "reason": backend.get("reason")
                or (
                    "Voice-chat streaming is active for this deployment."
                    if available and transport
                    else "Voice-chat streaming is not available here."
                ),
                "requires": list(VOICE_CHAT_REQUIREMENTS)
                if self.config.resolved_mode() != "voice_chat"
                else self.config.missing_voice_chat_env(),
                "credentials_present": self.config.voice_chat_credentials_present,
            },
            "database": stats,
            "chats": chats[:MAX_REPORTED_CHATS],
        }

    async def close(self) -> None:
        await self.manager.close()
        try:
            await self.chain.close()
        except Exception:  # pragma: no cover - shutdown best effort
            log.debug("Source chain close failed", exc_info=True)
        await self.db.close()
        if self.bot is not None:
            try:
                await self.bot.session.close()
            except Exception:  # pragma: no cover - shutdown best effort
                log.debug("Bot session close failed", exc_info=True)


def _create_bot(config: Config) -> Bot | None:
    if not config.bot_configured or not config.bot_token:
        return None
    return Bot(
        config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def _create_backend(config: Config, bot: Bot | None) -> PlaybackBackend:
    mode = config.resolved_mode()
    if mode == "voice_chat":
        log.info("Playback mode: voice_chat (MTProto user session)")
        return VoiceChatBackend(config)
    log.info("Playback mode: audio (Bot API audio messages)")
    return AudioMessageBackend(bot, MediaDownloader(config), config)


async def build_runtime(config: Config, *, bot: Bot | None = None) -> Runtime:
    """Create the database, sources, backend and player manager."""
    config.ensure_directories()
    db = await Database(config.database_path).connect()
    chain = build_chain(config)
    if bot is None:
        bot = _create_bot(config)
    backend = _create_backend(config, bot)
    manager = PlayerManager(db=db, chain=chain, backend=backend, config=config)
    runtime = Runtime(
        config=config,
        db=db,
        chain=chain,
        backend=backend,
        manager=manager,
        bot=bot,
    )

    from .bot.app import make_announcer  # local import keeps the layers decoupled

    manager.announce = make_announcer(runtime)
    return runtime
