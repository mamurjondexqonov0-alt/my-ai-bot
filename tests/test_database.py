"""SQLite persistence: per-chat isolation, queue ordering, state."""

from __future__ import annotations

from music_hub.models import PlaybackStatus, Track

from .conftest import sample_tracks


def _track(index: int = 1) -> Track:
    return sample_tracks(3)[index - 1]


async def test_chats_are_created_with_defaults(db):
    settings = await db.ensure_chat(100, "Group A")
    assert settings.chat_id == 100
    assert settings.volume == 100
    assert settings.title == "Group A"
    again = await db.get_chat(100)
    assert again is not None and again.chat_id == 100


async def test_queue_is_fifo_and_scoped_per_chat(db):
    await db.add_to_queue(100, _track(1), requested_by="Alice")
    await db.add_to_queue(100, _track(2), requested_by="Bob")
    await db.add_to_queue(200, _track(3), requested_by="Carol")

    assert await db.queue_length(100) == 2
    assert await db.queue_length(200) == 1

    first = await db.pop_next(100)
    assert first is not None and first.track.title == "Track 1"
    assert first.requested_by == "Alice"
    second = await db.pop_next(100)
    assert second is not None and second.track.title == "Track 2"
    assert await db.pop_next(100) is None
    # chat 200 is untouched
    assert await db.queue_length(200) == 1


async def test_queue_full_is_rejected(db):
    from music_hub.errors import QueueFullError
    import pytest

    await db.add_to_queue(100, _track(1), max_size=1)
    with pytest.raises(QueueFullError):
        await db.add_to_queue(100, _track(2), max_size=1)


async def test_clear_queue_returns_removed_count(db):
    await db.add_to_queue(100, _track(1))
    await db.add_to_queue(100, _track(2))
    assert await db.clear_queue(100) == 2
    assert await db.queue_length(100) == 0


async def test_state_roundtrip(db):
    await db.add_to_queue(100, _track(1))
    item = (await db.get_queue(100))[0]
    await db.save_state(100, PlaybackStatus.PLAYING, item, 12.5)
    status, current, position = await db.get_state(100)
    assert status is PlaybackStatus.PLAYING
    assert current is not None and current.track.title == "Track 1"
    assert position == 12.5

    await db.save_state(100, PlaybackStatus.IDLE, None, 0.0)
    status, current, _ = await db.get_state(100)
    assert status is PlaybackStatus.IDLE
    assert current is None


async def test_volume_is_persisted_per_chat(db):
    await db.ensure_chat(100)
    await db.ensure_chat(200)
    await db.set_volume(100, 35)
    assert (await db.get_chat(100)).volume == 35
    assert (await db.get_chat(200)).volume == 100


async def test_stats_and_list_chats(db):
    await db.add_to_queue(100, _track(1))
    await db.add_to_queue(100, _track(2))
    stats = await db.stats()
    assert stats["chats"] == 1
    assert stats["queued_tracks"] == 2
    chats = await db.list_chats()
    assert [c.chat_id for c in chats] == [100]
