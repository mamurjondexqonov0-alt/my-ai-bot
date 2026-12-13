"""Shared test fixtures.

No network, no Telegram, no paid services: a stub source, a stub downloader and
a recording bot session exercise the real code paths.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from music_hub.config import Config
from music_hub.db import Database
from music_hub.models import Track
from music_hub.player.backends import AudioMessageBackend
from music_hub.player.manager import PlayerManager
from music_hub.sources import SourceChain

TOKEN = "123456:TEST-TOKEN"


def make_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    env = {
        "BOT_TOKEN": TOKEN,
        "DATABASE_PATH": str(tmp_path / "music_hub.sqlite3"),
        "DOWNLOAD_DIR": str(tmp_path / "downloads"),
        "PLAYBACK_MODE": "audio",
        "AUTO_ADVANCE": "1",
        "LOG_LEVEL": "WARNING",
    }
    env.update(overrides)
    return env


@pytest.fixture
def config(tmp_path: Path) -> Config:
    config = Config.from_env(make_env(tmp_path, AUTO_ADVANCE="0"))
    config.ensure_directories()
    return config


@pytest.fixture
async def db(config: Config):
    database = await Database(config.database_path).connect()
    try:
        yield database
    finally:
        await database.close()


class StubSource:
    """Deterministic search provider."""

    name = "stub"

    def __init__(self, tracks: list[Track]) -> None:
        self.tracks = tracks
        self.queries: list[str] = []

    async def search(self, query: str, limit: int = 1) -> list[Track]:
        self.queries.append(query)
        lowered = query.lower()
        for track in self.tracks:
            if track.title.lower() in lowered:
                return [track]
        return self.tracks[:limit]

    async def close(self) -> None:
        return None


def sample_tracks(count: int = 3, duration: int = 30) -> list[Track]:
    return [
        Track(
            title=f"Track {index}",
            artist=f"Artist {index}",
            stream_url=f"https://example.invalid/{index}.mp3",
            provider="stub",
            duration=duration,
        )
        for index in range(1, count + 1)
    ]


@pytest.fixture
def source() -> StubSource:
    return StubSource(sample_tracks(3))


@pytest.fixture
def chain(source: StubSource) -> SourceChain:
    return SourceChain([source])


class StubDownloader:
    """Writes a tiny placeholder file instead of hitting the network."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.fetched: list[str] = []

    async def fetch(self, track: Track) -> Path:
        self.fetched.append(track.title)
        path = self.root / f"{track.title.replace(' ', '_')}.mp3"
        path.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00")
        return path


class StubBot:
    """Records what the backend would have sent to Telegram."""

    def __init__(self) -> None:
        self.messages: list[tuple[int, str]] = []
        self.audios: list[dict[str, Any]] = []

    async def send_message(self, chat_id: int, text: str, **kwargs: Any) -> Any:
        self.messages.append((int(chat_id), text))
        return None

    async def send_audio(self, **kwargs: Any) -> Any:
        self.audios.append(kwargs)
        return None


@pytest.fixture
def bot() -> StubBot:
    return StubBot()


@pytest.fixture
def downloader(tmp_path: Path) -> StubDownloader:
    return StubDownloader(tmp_path / "downloads")


@pytest.fixture
async def manager(
    config: Config,
    db: Database,
    chain: SourceChain,
    bot: StubBot,
    downloader: StubDownloader,
):
    backend = AudioMessageBackend(bot, downloader, config)  # type: ignore[arg-type]
    manager = PlayerManager(db=db, chain=chain, backend=backend, config=config)
    try:
        yield manager
    finally:
        await manager.close()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
