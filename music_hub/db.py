"""SQLite persistence layer (aiosqlite).

Every chat owns an isolated queue and playback state, which is what makes the
bot usable in many groups at the same time. All writes are explicit and short so
concurrent chats do not block each other.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

from .errors import QueueFullError
from .logging_setup import get_logger
from .models import ChatSettings, PlaybackStatus, QueueItem, Track

log = get_logger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    chat_id     INTEGER PRIMARY KEY,
    title       TEXT,
    mode        TEXT    NOT NULL DEFAULT 'auto',
    volume      INTEGER NOT NULL DEFAULT 100,
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS queue (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id         INTEGER NOT NULL,
    track_json      TEXT    NOT NULL,
    requested_by    TEXT,
    requested_by_id INTEGER,
    created_at      TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_queue_chat_id ON queue (chat_id, id);

CREATE TABLE IF NOT EXISTS playback_state (
    chat_id          INTEGER PRIMARY KEY,
    status           TEXT    NOT NULL DEFAULT 'idle',
    current_json     TEXT,
    position_seconds REAL    NOT NULL DEFAULT 0,
    updated_at       TEXT    NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """Thin async wrapper around a single SQLite file."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None

    # ------------------------------------------------------------------ lifecycle
    async def connect(self) -> "Database":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.executescript(_SCHEMA)
        await self._conn.commit()
        log.info("SQLite ready at %s", self.path)
        return self

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database.connect() must be awaited first")
        return self._conn

    # ------------------------------------------------------------------ chats
    async def ensure_chat(self, chat_id: int, title: str | None = None) -> ChatSettings:
        await self.conn.execute(
            """
            INSERT INTO chats (chat_id, title, mode, volume, created_at, updated_at)
            VALUES (?, ?, 'auto', 100, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                title = COALESCE(excluded.title, chats.title),
                updated_at = excluded.updated_at
            """,
            (chat_id, title, _now(), _now()),
        )
        await self.conn.commit()
        settings = await self.get_chat(chat_id)
        assert settings is not None
        return settings

    async def get_chat(self, chat_id: int) -> ChatSettings | None:
        async with self.conn.execute(
            "SELECT chat_id, title, mode, volume FROM chats WHERE chat_id = ?",
            (chat_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return ChatSettings(
            chat_id=row["chat_id"],
            title=row["title"],
            mode=row["mode"],
            volume=row["volume"],
        )

    async def set_volume(self, chat_id: int, volume: int) -> None:
        await self.conn.execute(
            "UPDATE chats SET volume = ?, updated_at = ? WHERE chat_id = ?",
            (volume, _now(), chat_id),
        )
        await self.conn.commit()

    async def set_mode(self, chat_id: int, mode: str) -> None:
        await self.conn.execute(
            "UPDATE chats SET mode = ?, updated_at = ? WHERE chat_id = ?",
            (mode, _now(), chat_id),
        )
        await self.conn.commit()

    async def list_chats(self) -> list[ChatSettings]:
        async with self.conn.execute(
            "SELECT chat_id, title, mode, volume FROM chats ORDER BY created_at"
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            ChatSettings(
                chat_id=r["chat_id"], title=r["title"], mode=r["mode"], volume=r["volume"]
            )
            for r in rows
        ]

    # ------------------------------------------------------------------ queue
    async def queue_length(self, chat_id: int) -> int:
        async with self.conn.execute(
            "SELECT COUNT(*) AS n FROM queue WHERE chat_id = ?", (chat_id,)
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["n"]) if row else 0

    async def add_to_queue(
        self,
        chat_id: int,
        track: Track,
        *,
        requested_by: str | None = None,
        requested_by_id: int | None = None,
        max_size: int = 50,
    ) -> int:
        """Append a track and return its 1-based position in the queue."""
        length = await self.queue_length(chat_id)
        if length >= max_size:
            raise QueueFullError(
                f"The queue is full ({max_size} tracks). Use /stop to clear it.",
            )
        # A chat that only ever queued something must still be discoverable by
        # the dashboard, so make sure its settings row exists first.
        await self.conn.execute(
            """
            INSERT OR IGNORE INTO chats (chat_id, title, created_at, updated_at)
            VALUES (?, NULL, ?, ?)
            """,
            (chat_id, _now(), _now()),
        )
        cursor = await self.conn.execute(
            """
            INSERT INTO queue (chat_id, track_json, requested_by, requested_by_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (chat_id, track.to_json(), requested_by, requested_by_id, _now()),
        )
        await self.conn.commit()
        return length + 1

    @staticmethod
    def _row_to_item(row: aiosqlite.Row) -> QueueItem:
        return QueueItem(
            id=row["id"],
            chat_id=row["chat_id"],
            track=Track.from_json(row["track_json"]),
            requested_by=row["requested_by"],
            requested_by_id=row["requested_by_id"],
        )

    async def get_queue(self, chat_id: int, limit: int = 100) -> list[QueueItem]:
        async with self.conn.execute(
            "SELECT * FROM queue WHERE chat_id = ? ORDER BY id LIMIT ?",
            (chat_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_item(r) for r in rows]

    async def pop_next(self, chat_id: int) -> QueueItem | None:
        async with self.conn.execute(
            "SELECT * FROM queue WHERE chat_id = ? ORDER BY id LIMIT 1", (chat_id,)
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        await self.conn.execute("DELETE FROM queue WHERE id = ?", (row["id"],))
        await self.conn.commit()
        return self._row_to_item(row)

    async def clear_queue(self, chat_id: int) -> int:
        cursor = await self.conn.execute("DELETE FROM queue WHERE chat_id = ?", (chat_id,))
        await self.conn.commit()
        return int(cursor.rowcount or 0)

    # ------------------------------------------------------------------ state
    async def save_state(
        self,
        chat_id: int,
        status: PlaybackStatus,
        current: QueueItem | None,
        position_seconds: float = 0.0,
    ) -> None:
        current_json = (
            json.dumps(
                {
                    "id": current.id,
                    "chat_id": current.chat_id,
                    "track": current.track.to_dict(),
                    "requested_by": current.requested_by,
                    "requested_by_id": current.requested_by_id,
                }
            )
            if current is not None
            else None
        )
        await self.conn.execute(
            """
            INSERT INTO playback_state
                (chat_id, status, current_json, position_seconds, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                status = excluded.status,
                current_json = excluded.current_json,
                position_seconds = excluded.position_seconds,
                updated_at = excluded.updated_at
            """,
            (chat_id, status.value, current_json, position_seconds, _now()),
        )
        await self.conn.commit()

    async def get_state(
        self, chat_id: int
    ) -> tuple[PlaybackStatus, QueueItem | None, float]:
        async with self.conn.execute(
            "SELECT status, current_json, position_seconds FROM playback_state WHERE chat_id = ?",
            (chat_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return PlaybackStatus.IDLE, None, 0.0
        current: QueueItem | None = None
        if row["current_json"]:
            data = json.loads(row["current_json"])
            current = QueueItem(
                id=data["id"],
                chat_id=data["chat_id"],
                track=Track.from_dict(data["track"]),
                requested_by=data.get("requested_by"),
                requested_by_id=data.get("requested_by_id"),
            )
        try:
            status = PlaybackStatus(row["status"])
        except ValueError:  # pragma: no cover - defensive against manual edits
            status = PlaybackStatus.IDLE
        return status, current, float(row["position_seconds"] or 0.0)

    # ------------------------------------------------------------------ stats
    async def stats(self) -> dict[str, int]:
        async with self.conn.execute("SELECT COUNT(*) AS n FROM chats") as cursor:
            chats = int((await cursor.fetchone())["n"])
        async with self.conn.execute("SELECT COUNT(*) AS n FROM queue") as cursor:
            queued = int((await cursor.fetchone())["n"])
        async with self.conn.execute(
            "SELECT COUNT(*) AS n FROM playback_state WHERE status != 'idle'"
        ) as cursor:
            active = int((await cursor.fetchone())["n"])
        return {"chats": chats, "queued_tracks": queued, "active_players": active}
