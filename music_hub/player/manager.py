"""Per-chat player state machine.

The manager owns the queue, the current track, pause/resume/skip/stop and the
volume for every chat independently. Playback is delegated to a backend; when a
backend reports it cannot do something (for example pausing a file Telegram has
already delivered) the manager says so instead of pretending.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from ..config import Config
from ..db import Database
from ..errors import NothingPlayingError, PlaybackError
from ..logging_setup import get_logger
from ..models import PlaybackStatus, PlayerSnapshot, QueueItem, Track
from ..sources import SourceChain
from .backends import PlaybackBackend

log = get_logger(__name__)

Announcer = Callable[[int, str, PlayerSnapshot], Awaitable[None]]

EVENT_STARTED = "started"
EVENT_FINISHED = "finished"
EVENT_FAILED = "failed"


@dataclass(slots=True)
class EnqueueResult:
    item: QueueItem
    position: int
    started: bool
    snapshot: PlayerSnapshot


class PlayerManager:
    """Coordinates queue persistence with a :class:`PlaybackBackend`."""

    def __init__(
        self,
        *,
        db: Database,
        chain: SourceChain,
        backend: PlaybackBackend,
        config: Config,
        announce: Announcer | None = None,
    ) -> None:
        self.db = db
        self.chain = chain
        self.backend = backend
        self.config = config
        self.announce = announce
        self._locks: dict[int, asyncio.Lock] = {}
        self._timers: dict[int, asyncio.Task[None]] = {}
        self._started_at: dict[int, float] = {}
        self._durations: dict[int, float] = {}

    # ------------------------------------------------------------------ helpers
    def _lock(self, chat_id: int) -> asyncio.Lock:
        lock = self._locks.get(chat_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[chat_id] = lock
        return lock

    async def _notify(self, chat_id: int, event: str, snapshot: PlayerSnapshot) -> None:
        if self.announce is None:
            return
        try:
            await self.announce(chat_id, event, snapshot)
        except Exception:  # announcing must never break playback
            log.warning("Announcement %s for chat %s failed", event, chat_id, exc_info=True)

    def _cancel_timer(self, chat_id: int) -> None:
        task = self._timers.pop(chat_id, None)
        if task is None or task.done():
            return
        # Auto-advance reschedules from inside the running timer task; cancelling
        # that same task here would abort its own announcement mid-flight.
        try:
            running = asyncio.current_task()
        except RuntimeError:  # pragma: no cover - no running loop
            running = None
        if task is not running:
            task.cancel()

    def _elapsed(self, chat_id: int) -> float:
        started = self._started_at.get(chat_id)
        if started is None:
            return 0.0
        return max(0.0, asyncio.get_running_loop().time() - started)

    def _schedule_advance(self, chat_id: int, item: QueueItem, duration: float) -> None:
        self._cancel_timer(chat_id)
        if not self.config.auto_advance or duration <= 0:
            return
        self._durations[chat_id] = duration

        async def _advance() -> None:
            try:
                await asyncio.sleep(duration)
                async with self._lock(chat_id):
                    status, current, _ = await self.db.get_state(chat_id)
                    if status is not PlaybackStatus.PLAYING or current is None:
                        return
                    if current.id != item.id:
                        return
                    log.info("Track finished in chat %s: %s", chat_id, item.track.title)
                    try:
                        next_item = await self._start_next_locked(chat_id, previous=item)
                    except PlaybackError:
                        await self._notify(chat_id, EVENT_FAILED, await self.snapshot(chat_id))
                        return
                    if next_item is None:
                        await self._notify(chat_id, EVENT_FINISHED, await self.snapshot(chat_id))
                    else:
                        await self._notify(chat_id, EVENT_STARTED, await self.snapshot(chat_id))
            except asyncio.CancelledError:  # pragma: no cover - normal cancellation
                raise
            except Exception:
                log.exception("Auto-advance failed in chat %s", chat_id)

        self._timers[chat_id] = asyncio.create_task(_advance())

    # ------------------------------------------------------------------ reading
    async def snapshot(self, chat_id: int) -> PlayerSnapshot:
        status, current, position = await self.db.get_state(chat_id)
        settings = await self.db.get_chat(chat_id)
        queue = await self.db.get_queue(chat_id)
        available, reason = await self.backend.availability()
        note = None
        if status is PlaybackStatus.PLAYING:
            position = self._elapsed(chat_id) or position
        if not available and status is not PlaybackStatus.IDLE:
            note = reason
        elif not self.backend.supports_transport and status is PlaybackStatus.PLAYING:
            note = (
                "Audio mode: the file is playing in Telegram's own player, "
                "so the bot controls queue advancement only."
            )
        return PlayerSnapshot(
            chat_id=chat_id,
            status=status,
            current=current,
            queue=queue,
            volume=settings.volume if settings else self.config.default_volume,
            mode=settings.mode if settings else self.config.resolved_mode(),
            backend=self.backend.name,
            position_seconds=position,
            transport_controls=self.backend.supports_transport,
            note=note,
        )

    # ------------------------------------------------------------------ commands
    async def enqueue(
        self,
        chat_id: int,
        query: str | Track,
        *,
        requester_name: str | None = None,
        requester_id: int | None = None,
        chat_title: str | None = None,
    ) -> EnqueueResult:
        """Resolve ``query`` (or take an already resolved :class:`Track`) and queue it."""
        async with self._lock(chat_id):
            await self.db.ensure_chat(chat_id, chat_title)
            if isinstance(query, Track):
                track = query
            else:
                tracks = await self.chain.resolve(query, limit=1)
                track = tracks[0]
            position = await self.db.add_to_queue(
                chat_id,
                track,
                requested_by=requester_name,
                requested_by_id=requester_id,
                max_size=self.config.max_queue_size,
            )
            status, _, _ = await self.db.get_state(chat_id)
            started = False
            item = QueueItem(
                id=-1,
                chat_id=chat_id,
                track=track,
                requested_by=requester_name,
                requested_by_id=requester_id,
            )
            if status is PlaybackStatus.IDLE:
                started_item = await self._start_next_locked(chat_id)
                if started_item is not None:
                    started = True
                    item = started_item
            snapshot = await self.snapshot(chat_id)
            return EnqueueResult(item=item, position=position, started=started, snapshot=snapshot)

    async def pause(self, chat_id: int) -> PlayerSnapshot:
        async with self._lock(chat_id):
            status, current, position = await self.db.get_state(chat_id)
            if status is not PlaybackStatus.PLAYING or current is None:
                raise NothingPlayingError("Nothing is playing right now.")
            position = self._elapsed(chat_id) or position
            if self.backend.supports_transport:
                await self.backend.pause(chat_id)
            self._cancel_timer(chat_id)
            self._started_at.pop(chat_id, None)
            await self.db.save_state(chat_id, PlaybackStatus.PAUSED, current, position)
            snapshot = await self.snapshot(chat_id)
            if not self.backend.supports_transport:
                snapshot.note = (
                    "Paused MUSIC HUB's queue. The audio file Telegram already "
                    "delivered keeps playing in your client — use its own player "
                    "to pause the sound."
                )
            return snapshot

    async def resume(self, chat_id: int) -> PlayerSnapshot:
        async with self._lock(chat_id):
            status, current, position = await self.db.get_state(chat_id)
            if status is not PlaybackStatus.PAUSED or current is None:
                raise NothingPlayingError("Nothing is paused right now.")
            if self.backend.supports_transport:
                await self.backend.resume(chat_id)
            self._started_at[chat_id] = asyncio.get_running_loop().time()
            remaining = max(
                0.0, self._durations.get(chat_id, float(current.track.duration or 0)) - position
            )
            await self.db.save_state(chat_id, PlaybackStatus.PLAYING, current, position)
            self._schedule_advance(chat_id, current, remaining)
            snapshot = await self.snapshot(chat_id)
            if not self.backend.supports_transport:
                snapshot.note = "Resumed MUSIC HUB's queue advancement."
            return snapshot

    async def skip(self, chat_id: int) -> PlayerSnapshot:
        async with self._lock(chat_id):
            status, current, _ = await self.db.get_state(chat_id)
            pending = await self.db.queue_length(chat_id)
            if current is None and pending == 0:
                raise NothingPlayingError("Nothing is playing and the queue is empty.")
            if self.backend.supports_transport:
                await self.backend.stop(chat_id)
            self._cancel_timer(chat_id)
            self._started_at.pop(chat_id, None)
            await self._start_next_locked(chat_id, previous=current)
            return await self.snapshot(chat_id)

    async def stop(self, chat_id: int) -> tuple[PlayerSnapshot, int]:
        async with self._lock(chat_id):
            if self.backend.supports_transport:
                await self.backend.stop(chat_id)
            self._cancel_timer(chat_id)
            self._started_at.pop(chat_id, None)
            removed = await self.db.clear_queue(chat_id)
            await self.db.save_state(chat_id, PlaybackStatus.IDLE, None, 0.0)
            return await self.snapshot(chat_id), removed

    async def set_volume(self, chat_id: int, volume: int) -> PlayerSnapshot:
        clamped = max(1, min(200, int(volume)))
        async with self._lock(chat_id):
            await self.db.ensure_chat(chat_id)
            await self.db.set_volume(chat_id, clamped)
            if self.backend.supports_transport:
                status, _, _ = await self.db.get_state(chat_id)
                if status is not PlaybackStatus.IDLE:
                    await self.backend.set_volume(chat_id, clamped)
            snapshot = await self.snapshot(chat_id)
            if not self.backend.supports_transport:
                snapshot.note = (
                    "Volume is stored for voice-chat streaming. In audio mode the "
                    "file is already in the chat, so Telegram's player controls loudness."
                )
            return snapshot

    # ------------------------------------------------------------------ internals
    async def _start_next_locked(
        self, chat_id: int, previous: QueueItem | None = None
    ) -> QueueItem | None:
        item = await self.db.pop_next(chat_id)
        if item is None:
            self._cancel_timer(chat_id)
            self._started_at.pop(chat_id, None)
            await self.db.save_state(chat_id, PlaybackStatus.IDLE, None, 0.0)
            return None
        try:
            duration = await self.backend.start(chat_id, item.track)
        except PlaybackError as exc:
            log.error("Backend failed for chat %s: %s", chat_id, exc)
            self._cancel_timer(chat_id)
            self._started_at.pop(chat_id, None)
            await self.db.save_state(chat_id, PlaybackStatus.IDLE, None, 0.0)
            raise
        self._started_at[chat_id] = asyncio.get_running_loop().time()
        self._durations[chat_id] = duration
        await self.db.save_state(chat_id, PlaybackStatus.PLAYING, item, 0.0)
        self._schedule_advance(chat_id, item, duration)
        return item

    async def backend_report(self) -> dict[str, object]:
        available, reason = await self.backend.availability()
        return {
            "name": self.backend.name,
            "available": available,
            "reason": reason,
            "transport_controls": self.backend.supports_transport,
        }

    async def close(self) -> None:
        for chat_id in list(self._timers):
            self._cancel_timer(chat_id)
        try:
            await self.backend.close()
        except Exception:  # pragma: no cover - shutdown best effort
            log.debug("Backend close failed", exc_info=True)
