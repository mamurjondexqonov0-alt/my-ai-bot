"""Player manager: queue, pause/resume/skip/stop, volume, auto-advance, isolation."""

from __future__ import annotations

import asyncio

import pytest

from music_hub.config import Config
from music_hub.errors import NothingPlayingError, PlaybackError
from music_hub.models import PlaybackStatus
from music_hub.player.backends import AudioMessageBackend
from music_hub.player.manager import PlayerManager

from .conftest import make_env, sample_tracks


def build_manager(db, chain, downloader, bot, tmp_path, **env):
    """Real manager + real audio backend, with stub transport and downloader."""
    config = Config.from_env(make_env(tmp_path, PLAYBACK_MODE="audio", **env))
    backend = AudioMessageBackend(bot, downloader, config)
    manager = PlayerManager(db=db, chain=chain, backend=backend, config=config)
    return manager, backend


async def test_enqueue_starts_playback_immediately(db, chain, downloader, bot, tmp_path):
    manager, backend = build_manager(db, chain, downloader, bot, tmp_path)
    track = sample_tracks(3)[0]
    result = await manager.enqueue(500, track, requester_name="Alice")

    assert result.started is True
    assert result.position == 1
    assert result.snapshot.status is PlaybackStatus.PLAYING
    assert result.snapshot.current is not None
    assert result.snapshot.current.track.title == track.title
    # a real audio message was delivered, not a simulated one
    assert backend.sent == [(500, track.title)]
    await manager.close()


async def test_second_track_is_queued_not_played(db, chain, downloader, bot, tmp_path):
    manager, backend = build_manager(db, chain, downloader, bot, tmp_path)
    tracks = sample_tracks(3)
    await manager.enqueue(500, tracks[0])
    result = await manager.enqueue(500, tracks[1])

    assert result.started is False
    # the playing track left the queue, so the new one is its first entry
    assert result.position == 1
    assert len(backend.sent) == 1
    snapshot = await manager.snapshot(500)
    assert snapshot.queue_length == 1
    await manager.close()


async def test_pause_and_resume(db, chain, downloader, bot, tmp_path):
    manager, _ = build_manager(db, chain, downloader, bot, tmp_path)
    await manager.enqueue(500, sample_tracks(3)[0])

    paused = await manager.pause(500)
    assert paused.status is PlaybackStatus.PAUSED
    assert paused.transport_controls is False  # Telegram owns the delivered file
    assert paused.note  # honest explanation is present

    resumed = await manager.resume(500)
    assert resumed.status is PlaybackStatus.PLAYING
    await manager.close()


async def test_pause_without_track_fails_loudly(db, chain, downloader, bot, tmp_path):
    manager, _ = build_manager(db, chain, downloader, bot, tmp_path)
    with pytest.raises(NothingPlayingError):
        await manager.pause(999)
    with pytest.raises(NothingPlayingError):
        await manager.resume(999)
    await manager.close()


async def test_skip_advances_to_next_track(db, chain, downloader, bot, tmp_path):
    manager, backend = build_manager(db, chain, downloader, bot, tmp_path)
    tracks = sample_tracks(3)
    await manager.enqueue(500, tracks[0])
    await manager.enqueue(500, tracks[1])

    snapshot = await manager.skip(500)
    assert snapshot.current is not None
    assert snapshot.current.track.title == tracks[1].title
    assert snapshot.status is PlaybackStatus.PLAYING
    assert len(backend.sent) == 2
    assert snapshot.queue_length == 0
    await manager.close()


async def test_skip_last_track_goes_idle(db, chain, downloader, bot, tmp_path):
    manager, _ = build_manager(db, chain, downloader, bot, tmp_path)
    await manager.enqueue(500, sample_tracks(3)[0])
    snapshot = await manager.skip(500)
    assert snapshot.status is PlaybackStatus.IDLE
    assert snapshot.current is None
    await manager.close()


async def test_stop_clears_queue(db, chain, downloader, bot, tmp_path):
    manager, _ = build_manager(db, chain, downloader, bot, tmp_path)
    for track in sample_tracks(3):
        await manager.enqueue(500, track)

    snapshot, removed = await manager.stop(500)
    assert snapshot.status is PlaybackStatus.IDLE
    assert snapshot.current is None
    assert removed == 2
    assert snapshot.queue_length == 0
    await manager.close()


async def test_volume_is_clamped_and_persisted(db, chain, downloader, bot, tmp_path):
    manager, _ = build_manager(db, chain, downloader, bot, tmp_path)
    assert (await manager.snapshot(500)).volume == 100

    high = await manager.set_volume(500, 500)
    assert high.volume == 200
    low = await manager.set_volume(500, -20)
    assert low.volume == 1

    stored = await manager.set_volume(500, 65)
    assert stored.volume == 65
    assert (await db.get_chat(500)).volume == 65
    await manager.close()


async def test_chats_are_independent(db, chain, downloader, bot, tmp_path):
    manager, backend = build_manager(db, chain, downloader, bot, tmp_path)
    tracks = sample_tracks(3)
    await manager.enqueue(500, tracks[0])
    await manager.enqueue(600, tracks[1])
    await manager.enqueue(600, tracks[2])
    await manager.pause(600)

    chat_500 = await manager.snapshot(500)
    chat_600 = await manager.snapshot(600)
    assert chat_500.status is PlaybackStatus.PLAYING
    assert chat_600.status is PlaybackStatus.PAUSED
    assert chat_500.current.track.title == tracks[0].title
    assert chat_600.current.track.title == tracks[1].title
    assert chat_600.queue_length == 1
    assert chat_500.queue_length == 0
    assert len(backend.sent) == 2

    # stopping one group leaves the other untouched
    await manager.stop(500)
    assert (await manager.snapshot(600)).status is PlaybackStatus.PAUSED
    await manager.close()


async def test_auto_advance_moves_to_next_track(db, chain, downloader, bot, tmp_path):
    manager, backend = build_manager(db, chain, downloader, bot, tmp_path, AUTO_ADVANCE="1")
    events: list[tuple[int, str, str | None]] = []

    async def announce(chat_id, event, snapshot):
        events.append(
            (chat_id, event, snapshot.current.track.title if snapshot.current else None)
        )

    manager.announce = announce
    tracks = sample_tracks(3)
    tracks[0].duration = 1  # keep the test fast; advancement uses the reported duration
    await manager.enqueue(500, tracks[0])
    await manager.enqueue(500, tracks[1])

    await asyncio.sleep(1.6)
    snapshot = await manager.snapshot(500)
    assert snapshot.current is not None
    assert snapshot.current.track.title == tracks[1].title
    assert len(backend.sent) == 2
    assert any(event == "started" for _, event, _ in events)
    await manager.close()


async def test_backend_report_is_honest(db, chain, downloader, bot, tmp_path):
    manager, _ = build_manager(db, chain, downloader, bot, tmp_path)
    report = await manager.backend_report()
    assert report["name"] == "audio_message"
    assert report["available"] is True
    assert report["transport_controls"] is False
    await manager.close()


async def test_failed_start_raises_instead_of_pretending(db, chain, downloader, bot, tmp_path):
    manager, backend = build_manager(db, chain, downloader, bot, tmp_path)

    async def failing_start(chat_id, track):
        raise PlaybackError("Telegram rejected the audio upload")

    backend.start = failing_start  # type: ignore[method-assign]
    with pytest.raises(PlaybackError):
        await manager.enqueue(500, sample_tracks(3)[0])
    snapshot = await manager.snapshot(500)
    assert snapshot.status is PlaybackStatus.IDLE
    assert snapshot.current is None
    await manager.close()
