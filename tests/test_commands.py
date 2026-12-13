"""End-to-end command tests: every command goes through the real aiogram
dispatcher with a recording session, so routing, parsing, keyboards and replies
are all exercised without contacting Telegram.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from music_hub.bot import keyboards as kb
from music_hub.bot.app import build_dispatcher
from music_hub.config import Config
from music_hub.db import Database
from music_hub.models import PlaybackStatus
from music_hub.player.backends import AudioMessageBackend
from music_hub.player.manager import PlayerManager
from music_hub.runtime import Runtime
from music_hub.sources import SourceChain

from .conftest import TOKEN, StubBot, StubDownloader, StubSource, make_env, sample_tracks

TEXT_METHODS = ("SendMessage", "EditMessageText")
GROUP = 100


class RecordingSession(BaseSession):
    """Captures every Bot API call and answers with plausible objects."""

    def __init__(self) -> None:
        super().__init__()
        self.methods: list[Any] = []

    async def close(self) -> None:  # pragma: no cover - trivial
        return None

    async def stream_content(self, *args: Any, **kwargs: Any):  # pragma: no cover
        yield b""

    async def make_request(self, bot: Bot, method: Any, timeout: int | None = None) -> Any:
        self.methods.append(method)
        name = type(method).__name__
        if name == "GetMe":
            return User(id=777, is_bot=True, first_name="MUSIC HUB", username="music_hub_bot")
        if name == "AnswerCallbackQuery":
            return True
        chat_id = int(getattr(method, "chat_id", 1) or 1)
        text = getattr(method, "text", None) or getattr(method, "caption", None) or ""
        message = Message(
            message_id=len(self.methods),
            date=datetime.now(timezone.utc),
            chat=Chat(id=chat_id, type="supergroup", title="Test Group"),
            text=text,
        )
        message.as_(bot)
        return message


class Harness(SimpleNamespace):
    def texts(self) -> list[str]:
        return [
            m.text
            for m in self.session.methods
            if type(m).__name__ in TEXT_METHODS and getattr(m, "text", None)
        ]

    def last_text(self) -> str:
        texts = self.texts()
        assert texts, "the bot did not reply"
        return texts[-1]

    def audios(self) -> list[Any]:
        """Audio files the backend really delivered to a chat."""
        return list(self.backend.sent)

    def markups(self) -> list[Any]:
        return [m.reply_markup for m in self.session.methods if getattr(m, "reply_markup", None)]

    def reset(self) -> None:
        self.session.methods.clear()

    def next_update_id(self) -> int:
        self._counter += 1
        return self._counter


@pytest.fixture
async def harness(tmp_path):
    config = Config.from_env(make_env(tmp_path, AUTO_ADVANCE="0"))
    config.ensure_directories()
    database = await Database(config.database_path).connect()
    session = RecordingSession()
    bot = Bot(token=TOKEN, session=session)
    stub_bot = StubBot()
    backend = AudioMessageBackend(stub_bot, StubDownloader(tmp_path / "downloads"), config)
    chain = SourceChain([StubSource(sample_tracks(4))])
    manager = PlayerManager(db=database, chain=chain, backend=backend, config=config)
    runtime = Runtime(
        config=config,
        db=database,
        chain=chain,
        backend=backend,
        manager=manager,
        bot=bot,
        bot_username="music_hub_bot",
    )
    dispatcher = build_dispatcher(runtime)
    h = Harness(
        runtime=runtime,
        manager=manager,
        dispatcher=dispatcher,
        bot=bot,
        session=session,
        backend=backend,
        db=database,
        _counter=1000,
    )
    try:
        yield h
    finally:
        await manager.close()
        await database.close()


async def send_command(h: Harness, text: str, chat_id: int = GROUP, user_id: int = 42) -> None:
    message = Message(
        message_id=h.next_update_id(),
        date=datetime.now(timezone.utc),
        chat=Chat(id=chat_id, type="supergroup", title=f"Group {chat_id}"),
        from_user=User(id=user_id, is_bot=False, first_name="Alice"),
        text=text,
    )
    message.as_(h.bot)
    await h.dispatcher.feed_update(h.bot, Update(update_id=h.next_update_id(), message=message))


async def press(h: Harness, data: str, chat_id: int = GROUP) -> None:
    message = Message(
        message_id=h.next_update_id(),
        date=datetime.now(timezone.utc),
        chat=Chat(id=chat_id, type="supergroup", title=f"Group {chat_id}"),
        text="player",
    )
    message.as_(h.bot)
    callback = CallbackQuery(
        id=str(h.next_update_id()),
        from_user=User(id=42, is_bot=False, first_name="Alice"),
        chat_instance="test-instance",
        message=message,
        data=data,
    )
    callback.as_(h.bot)
    await h.dispatcher.feed_update(h.bot, Update(update_id=h.next_update_id(), callback_query=callback))


# ------------------------------------------------------------------- /start
async def test_start_welcome_and_keyboard(harness: Harness):
    await send_command(harness, "/start")
    text = harness.last_text()
    assert "MUSIC HUB" in text
    assert "/play" in text
    markup = harness.markups()[-1]
    assert markup is not None
    buttons = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert kb.CB_QUEUE in buttons and kb.CB_HELP in buttons


async def test_help_command(harness: Harness):
    await send_command(harness, "/help")
    text = harness.last_text()
    for command in ("/play", "/pause", "/resume", "/skip", "/stop", "/queue", "/volume"):
        assert command in text


# -------------------------------------------------------------------- /play
async def test_play_without_query_explains_usage(harness: Harness):
    await send_command(harness, "/play")
    assert "/play" in harness.last_text()
    assert harness.audios() == []


async def test_play_starts_real_audio_and_shows_now_playing(harness: Harness):
    await send_command(harness, "/play track 1")
    assert len(harness.audios()) == 1
    text = harness.last_text()
    assert "Track 1" in text
    assert "Artist 1" in text
    snapshot = await harness.manager.snapshot(GROUP)
    assert snapshot.status is PlaybackStatus.PLAYING
    assert snapshot.current is not None and snapshot.current.track.title == "Track 1"


async def test_play_queues_second_song(harness: Harness):
    await send_command(harness, "/play track 1")
    await send_command(harness, "/play track 2")
    text = harness.last_text()
    assert "Queued at position" in text and "1 track(s) waiting" in text
    assert len(harness.audios()) == 1
    assert (await harness.manager.snapshot(GROUP)).queue_length == 1


async def test_play_rejects_overlong_query(harness: Harness):
    await send_command(harness, "/play " + "x" * 400)
    assert "too long" in harness.last_text().lower()
    assert harness.audios() == []


async def test_play_reports_source_failure_instead_of_pretending(harness: Harness):
    async def failing(query: str, limit: int = 1):
        return []

    harness.runtime.chain.sources[0].search = failing  # type: ignore[attr-defined]
    await send_command(harness, "/play nothing at all")
    text = harness.last_text()
    assert "⚠️" in text or "no" in text.lower()
    assert harness.audios() == []
    assert (await harness.manager.snapshot(GROUP)).status is PlaybackStatus.IDLE


# ------------------------------------------------------- /pause and /resume
async def test_pause_and_resume_commands(harness: Harness):
    await send_command(harness, "/play track 1")
    await send_command(harness, "/pause")
    assert "Paused" in harness.last_text()
    assert (await harness.manager.snapshot(GROUP)).status is PlaybackStatus.PAUSED

    await send_command(harness, "/resume")
    assert "Resumed" in harness.last_text()
    assert (await harness.manager.snapshot(GROUP)).status is PlaybackStatus.PLAYING


async def test_pause_without_playback_explains(harness: Harness):
    await send_command(harness, "/pause")
    assert "⚠️" in harness.last_text()


# -------------------------------------------------------------------- /skip
async def test_skip_advances_and_plays_next(harness: Harness):
    await send_command(harness, "/play track 1")
    await send_command(harness, "/play track 2")
    await send_command(harness, "/skip")
    text = harness.last_text()
    assert "Track 2" in text
    assert len(harness.audios()) == 2
    snapshot = await harness.manager.snapshot(GROUP)
    assert snapshot.current.track.title == "Track 2"


async def test_skip_on_last_track_reports_empty_queue(harness: Harness):
    await send_command(harness, "/play track 1")
    await send_command(harness, "/skip")
    assert "Nothing left in the queue" in harness.last_text()
    assert (await harness.manager.snapshot(GROUP)).status is PlaybackStatus.IDLE


# -------------------------------------------------------------------- /stop
async def test_stop_clears_queue(harness: Harness):
    await send_command(harness, "/play track 1")
    await send_command(harness, "/play track 2")
    await send_command(harness, "/stop")
    text = harness.last_text()
    assert "Playback stopped" in text
    assert "Cleared 1 track" in text
    snapshot = await harness.manager.snapshot(GROUP)
    assert snapshot.status is PlaybackStatus.IDLE
    assert snapshot.queue_length == 0


# ------------------------------------------------------------------- /queue
async def test_queue_shows_current_and_waiting(harness: Harness):
    await send_command(harness, "/play track 1")
    await send_command(harness, "/play track 2")
    await send_command(harness, "/queue")
    text = harness.last_text()
    assert "Track 1" in text and "Track 2" in text


async def test_queue_empty_message(harness: Harness):
    await send_command(harness, "/queue")
    assert "empty" in harness.last_text().lower()


# ------------------------------------------------------------------ /volume
async def test_volume_sets_value(harness: Harness):
    await send_command(harness, "/play track 1")
    await send_command(harness, "/volume 55")
    assert "Volume 55%" in harness.last_text()
    assert (await harness.manager.snapshot(GROUP)).volume == 55


async def test_volume_without_argument_shows_current(harness: Harness):
    await send_command(harness, "/volume")
    assert "100%" in harness.last_text()


async def test_volume_is_clamped(harness: Harness):
    await send_command(harness, "/volume 9999")
    assert "Volume 200%" in harness.last_text()
    await send_command(harness, "/volume 0")
    assert "Volume 1%" in harness.last_text()


async def test_volume_rejects_non_numeric(harness: Harness):
    await send_command(harness, "/volume loud")
    assert "whole number" in harness.last_text().lower()


# ------------------------------------------------------------------ /status
async def test_status_reports_mode_and_voice_chat_capability(harness: Harness):
    await send_command(harness, "/status")
    text = harness.last_text()
    assert "audio" in text.lower()
    assert "voice" in text.lower()


# ---------------------------------------------------------------- callbacks
async def test_callback_pause_and_resume(harness: Harness):
    await send_command(harness, "/play track 1")
    harness.reset()
    await press(harness, kb.CB_PAUSE)
    assert (await harness.manager.snapshot(GROUP)).status is PlaybackStatus.PAUSED
    await press(harness, kb.CB_RESUME)
    assert (await harness.manager.snapshot(GROUP)).status is PlaybackStatus.PLAYING


async def test_callback_skip_and_stop(harness: Harness):
    await send_command(harness, "/play track 1")
    await send_command(harness, "/play track 2")
    await press(harness, kb.CB_SKIP)
    assert (await harness.manager.snapshot(GROUP)).current.track.title == "Track 2"
    await press(harness, kb.CB_STOP)
    assert (await harness.manager.snapshot(GROUP)).status is PlaybackStatus.IDLE


async def test_callback_volume_buttons(harness: Harness):
    await press(harness, kb.CB_VOL_UP)
    assert (await harness.manager.snapshot(GROUP)).volume == 110
    await press(harness, kb.CB_VOL_DOWN)
    assert (await harness.manager.snapshot(GROUP)).volume == 100


async def test_callback_queue_and_help(harness: Harness):
    await press(harness, kb.CB_QUEUE)
    assert "queue" in harness.last_text().lower()
    await press(harness, kb.CB_HELP)
    assert "/play" in harness.last_text()


async def test_callback_status(harness: Harness):
    await press(harness, kb.CB_STATUS)
    assert "voice" in harness.last_text().lower()


# ------------------------------------------------------- group independence
async def test_two_groups_are_independent(harness: Harness):
    other = 200
    await send_command(harness, "/play track 1", chat_id=GROUP)
    await send_command(harness, "/play track 2", chat_id=other)
    await send_command(harness, "/play track 3", chat_id=other)

    await send_command(harness, "/pause", chat_id=other)
    assert (await harness.manager.snapshot(GROUP)).status is PlaybackStatus.PLAYING
    assert (await harness.manager.snapshot(other)).status is PlaybackStatus.PAUSED
    assert (await harness.manager.snapshot(other)).current.track.title == "Track 2"

    await send_command(harness, "/volume 20", chat_id=other)
    assert (await harness.manager.snapshot(GROUP)).volume == 100
    assert (await harness.manager.snapshot(other)).volume == 20

    await send_command(harness, "/stop", chat_id=GROUP)
    assert (await harness.manager.snapshot(other)).current.track.title == "Track 2"

    # state survives in SQLite per chat
    chat_a = await harness.db.get_chat(GROUP)
    chat_b = await harness.db.get_chat(other)
    assert chat_a.volume == 100 and chat_b.volume == 20
