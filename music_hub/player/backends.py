"""Playback backends.

Two real backends exist; there is deliberately no "fake" backend.

``AudioMessageBackend``
    Uses the Bot API only. It downloads the actual audio file and posts it to the
    group as a Telegram audio message, so the audio really plays in the chat.
    Telegram clients own the transport of an already-sent file, so pause/resume
    cannot be enforced on the stream — the bot pauses its own pipeline instead
    and says so.

``VoiceChatBackend``
    Streams into a group voice chat through ``pytgcalls`` (MTProto + WebRTC). The
    Telegram Bot API cannot join a voice chat, so this backend needs a user
    session (``API_ID``/``API_HASH``/``SESSION_STRING``). It reports precisely why
    it is unavailable instead of pretending to play.
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

from ..config import Config
from ..errors import PlaybackError, TransportUnsupportedError
from ..logging_setup import get_logger
from ..models import Track
from ..sources import MediaDownloader

log = get_logger(__name__)


class PlaybackBackend(Protocol):
    """Contract every playback backend implements."""

    name: str
    supports_transport: bool

    async def availability(self) -> tuple[bool, str | None]:
        """Return ``(available, reason_if_not)``."""

    async def start(self, chat_id: int, track: Track) -> float:
        """Start playback and return the real duration in seconds."""

    async def pause(self, chat_id: int) -> None: ...

    async def resume(self, chat_id: int) -> None: ...

    async def stop(self, chat_id: int) -> None: ...

    async def set_volume(self, chat_id: int, volume: int) -> None: ...

    async def close(self) -> None: ...


class AudioMessageBackend:
    """Posts real audio files to the chat through the Bot API."""

    name = "audio_message"
    supports_transport = False

    def __init__(self, bot: Any, downloader: MediaDownloader, config: Config) -> None:
        self._bot = bot
        self._downloader = downloader
        self._config = config
        self.volume = config.default_volume
        #: ``(chat_id, title)`` for every file Telegram actually accepted.
        self.sent: list[tuple[int, str]] = []

    async def availability(self) -> tuple[bool, str | None]:
        if self._bot is None:
            return False, "Telegram bot is not configured"
        return True, None

    async def start(self, chat_id: int, track: Track) -> float:
        from aiogram.types import FSInputFile

        try:
            path = await self._downloader.fetch(track)
        except Exception as exc:
            raise PlaybackError(f"Could not download “{track.title}”: {exc}") from exc

        duration = track.duration or 0
        try:
            from ..sources import probe_duration

            measured = await probe_duration(path)
            if measured > 0:
                duration = int(measured)
        except Exception:  # pragma: no cover - probe is best effort
            log.debug("Duration probe failed for %s", path.name, exc_info=True)

        audio = FSInputFile(path, filename=track.suggested_filename or path.name)
        try:
            await self._bot.send_audio(
                chat_id=chat_id,
                audio=audio,
                title=track.title[:64],
                performer=(track.artist or "MUSIC HUB")[:64],
                duration=duration or None,
                caption=f"🎵 <b>{track.title}</b>",
                parse_mode="HTML",
            )
        except Exception as exc:
            raise PlaybackError(f"Telegram rejected the audio upload: {exc}") from exc

        self.sent.append((chat_id, track.title))
        log.info("Delivered audio to chat %s: %s (%ss)", chat_id, track.title, duration)
        return float(duration or 0)

    async def pause(self, chat_id: int) -> None:
        raise TransportUnsupportedError(
            "Telegram controls the transport of an audio file that was already "
            "sent, so the stream itself cannot be paused."
        )

    async def resume(self, chat_id: int) -> None:
        raise TransportUnsupportedError(
            "Telegram controls the transport of an audio file that was already sent."
        )

    async def stop(self, chat_id: int) -> None:
        return None

    async def set_volume(self, chat_id: int, volume: int) -> None:
        # The delivered file is played by Telegram, so only the stored
        # preference can change here.
        self.volume = volume

    async def close(self) -> None:
        return None


class VoiceChatBackend:
    """Streams into a Telegram group voice chat using pytgcalls + a user session."""

    name = "voice_chat"
    supports_transport = True

    def __init__(self, config: Config) -> None:
        self._config = config
        self._client: Any = None
        self._calls: Any = None
        self._lock = asyncio.Lock()

    async def availability(self) -> tuple[bool, str | None]:
        missing = self._config.missing_voice_chat_env()
        if missing:
            return False, (
                "Voice-chat streaming needs a Telegram user session "
                f"({', '.join(missing)} missing). The Bot API cannot join a voice chat."
            )
        try:
            import ntgcalls  # noqa: F401, PLC0415
            import pyrogram  # noqa: F401, PLC0415
            import pytgcalls  # noqa: F401, PLC0415
        except ImportError:
            return False, (
                "Voice-chat streaming libraries (pytgcalls, pyrogram, ntgcalls) are "
                "not installed in this image; install requirements-voice.txt on a "
                "glibc host. The Bot API cannot join a voice chat."
            )
        return True, None

    async def _ensure_calls(self) -> Any:
        async with self._lock:
            if self._calls is not None:
                return self._calls
            available, reason = await self.availability()
            if not available:
                raise PlaybackError(reason or "Voice-chat streaming is unavailable")

            from pyrogram import Client  # noqa: PLC0415
            from pytgcalls import PyTgCalls  # noqa: PLC0415

            client = Client(
                name="music_hub_userbot",
                api_id=self._config.api_id,
                api_hash=self._config.api_hash,
                session_string=self._config.session_string,
                no_updates=True,
                in_memory=True,
            )
            await client.start()
            calls = PyTgCalls(client)
            await calls.start()
            self._client = client
            self._calls = calls
            log.info("Voice-chat backend connected via MTProto")
            return calls

    async def start(self, chat_id: int, track: Track) -> float:
        calls = await self._ensure_calls()
        from pytgcalls.types import MediaStream  # noqa: PLC0415

        try:
            await calls.play(chat_id, MediaStream(track.stream_url))
        except Exception as exc:
            raise PlaybackError(f"Could not join/stream in this voice chat: {exc}") from exc
        await calls.set_volume_call(chat_id, self._config.default_volume)
        log.info("Streaming into voice chat %s: %s", chat_id, track.title)
        return float(track.duration or 0)

    async def pause(self, chat_id: int) -> None:
        calls = await self._ensure_calls()
        try:
            await calls.pause(chat_id)
        except Exception as exc:
            raise PlaybackError(f"Pause failed: {exc}") from exc

    async def resume(self, chat_id: int) -> None:
        calls = await self._ensure_calls()
        try:
            await calls.resume(chat_id)
        except Exception as exc:
            raise PlaybackError(f"Resume failed: {exc}") from exc

    async def stop(self, chat_id: int) -> None:
        if self._calls is None:
            return
        try:
            await self._calls.leave_call(chat_id)
        except Exception as exc:  # leaving a call that is already gone is fine
            log.debug("leave_call for %s failed: %s", chat_id, exc)

    async def set_volume(self, chat_id: int, volume: int) -> None:
        calls = await self._ensure_calls()
        try:
            await calls.set_volume_call(chat_id, volume)
        except Exception as exc:
            raise PlaybackError(f"Volume change failed: {exc}") from exc

    async def close(self) -> None:
        if self._calls is not None:
            try:
                await self._calls.stop()
            except Exception:  # pragma: no cover - shutdown best effort
                log.debug("Stopping pytgcalls failed", exc_info=True)
        if self._client is not None:
            try:
                await self._client.stop()
            except Exception:  # pragma: no cover
                log.debug("Stopping MTProto client failed", exc_info=True)
        self._calls = None
        self._client = None
