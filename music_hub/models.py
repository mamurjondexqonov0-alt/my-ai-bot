"""Domain models shared by the database, player and bot layers."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class PlaybackStatus(str, Enum):
    """State of one chat's player."""

    IDLE = "idle"
    PLAYING = "playing"
    PAUSED = "paused"

    @property
    def emoji(self) -> str:
        return {
            PlaybackStatus.IDLE: "⏹",
            PlaybackStatus.PLAYING: "▶️",
            PlaybackStatus.PAUSED: "⏸",
        }[self]

    @property
    def label(self) -> str:
        return {
            PlaybackStatus.IDLE: "Idle",
            PlaybackStatus.PLAYING: "Playing",
            PlaybackStatus.PAUSED: "Paused",
        }[self]


@dataclass(slots=True)
class Track:
    """A resolved, playable audio track."""

    title: str
    stream_url: str
    provider: str
    duration: int = 0
    artist: str | None = None
    webpage_url: str | None = None
    thumbnail: str | None = None
    suggested_filename: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "stream_url": self.stream_url,
            "provider": self.provider,
            "duration": self.duration,
            "artist": self.artist,
            "webpage_url": self.webpage_url,
            "thumbnail": self.thumbnail,
            "suggested_filename": self.suggested_filename,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Track":
        return cls(
            title=data["title"],
            stream_url=data["stream_url"],
            provider=data["provider"],
            duration=int(data.get("duration") or 0),
            artist=data.get("artist"),
            webpage_url=data.get("webpage_url"),
            thumbnail=data.get("thumbnail"),
            suggested_filename=data.get("suggested_filename"),
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict())

    @classmethod
    def from_json(cls, raw: str) -> "Track":
        return cls.from_dict(json.loads(raw))

    @property
    def display(self) -> str:
        return f"{self.artist} — {self.title}" if self.artist else self.title


@dataclass(slots=True)
class QueueItem:
    """A track waiting in (or taken from) a chat's queue."""

    id: int
    chat_id: int
    track: Track
    requested_by: str | None = None
    requested_by_id: int | None = None


@dataclass(slots=True)
class ChatSettings:
    chat_id: int
    title: str | None = None
    mode: str = "auto"
    volume: int = 100


@dataclass(slots=True)
class PlayerSnapshot:
    """Everything the UI needs to render the player for one chat."""

    chat_id: int
    status: PlaybackStatus = PlaybackStatus.IDLE
    current: QueueItem | None = None
    queue: list[QueueItem] = field(default_factory=list)
    volume: int = 100
    mode: str = "auto"
    backend: str = "none"
    position_seconds: float = 0.0
    transport_controls: bool = False
    note: str | None = None

    @property
    def queue_length(self) -> int:
        return len(self.queue)
