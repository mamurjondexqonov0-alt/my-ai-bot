"""User-facing message rendering (HTML parse mode)."""

from __future__ import annotations

import html

from ..models import PlayerSnapshot, PlaybackStatus

BRAND = "MUSIC HUB"


def esc(value: object) -> str:
    """Escape untrusted text for Telegram HTML messages."""
    return html.escape(str(value), quote=False)


def fmt_duration(seconds: float | int | None) -> str:
    total = int(seconds or 0)
    if total <= 0:
        return "--:--"
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def welcome_text(bot_username: str | None = None) -> str:
    mention = f"@{esc(bot_username)}" if bot_username else BRAND
    return (
        f"🎧 <b>{BRAND}</b>\n"
        "<i>Group music player</i>\n\n"
        "Add me to a group, then:\n"
        "1. Send /play <i>song title</i>\n"
        "2. Use the inline buttons to pause, skip or stop\n\n"
        f"Tap a button below or type /help for the full command list.\n\n"
        f"<i>Tip: give {mention} permission to send audio files in the group.</i>"
    )


def help_text() -> str:
    return (
        f"🎧 <b>{BRAND} — commands</b>\n\n"
        "<b>Playback</b>\n"
        "/play <i>title or URL</i> — search and queue a track\n"
        "/pause — pause playback\n"
        "/resume — resume playback\n"
        "/skip — skip to the next track\n"
        "/stop — stop playback and clear the queue\n\n"
        "<b>Queue</b>\n"
        "/queue — current track and what comes next\n\n"
        "<b>Audio</b>\n"
        "/volume <i>1-200</i> — set volume (or use the buttons)\n\n"
        "<b>Info</b>\n"
        "/status — playback mode and what the host supports\n\n"
        "Every group has its own queue, volume and playback state, so several "
        "groups can use the bot at the same time."
    )


def _track_line(snapshot: PlayerSnapshot) -> str:
    current = snapshot.current
    if current is None:
        return "<b>Nothing playing</b>"
    track = current.track
    artist = f"{esc(track.artist)}\n" if track.artist else ""
    return f"<b>{esc(track.title)}</b>\n{artist}"


def now_playing_text(snapshot: PlayerSnapshot, *, heading: str = "Now playing") -> str:
    status = snapshot.status
    lines = [f"{status.emoji} <b>{heading}</b>", "", _track_line(snapshot)]

    meta: list[str] = []
    if snapshot.current is not None:
        track = snapshot.current.track
        if track.duration:
            meta.append(f"⏱ {fmt_duration(track.duration)}")
        meta.append(f"🔎 {esc(track.provider)}")
        if snapshot.current.requested_by:
            meta.append(f"🙋 {esc(snapshot.current.requested_by)}")
    if meta:
        lines.append(" • ".join(meta))

    lines.append(f"📶 {status.label} • 🔊 {snapshot.volume}% • 📜 {snapshot.queue_length} queued")
    if snapshot.note:
        lines.append(f"\nℹ️ <i>{esc(snapshot.note)}</i>")
    return "\n".join(lines)


def queue_text(snapshot: PlayerSnapshot, limit: int = 10) -> str:
    lines = [f"📜 <b>Queue</b> — {snapshot.queue_length} track(s)\n"]
    if snapshot.current is not None:
        lines.append(
            f"{snapshot.status.emoji} <b>Now:</b> {esc(snapshot.current.track.display)}"
        )
    else:
        lines.append("⏹ <b>Now:</b> nothing playing")

    if not snapshot.queue:
        lines.append("\n<i>The queue is empty. Use /play to add a song.</i>")
        return "\n".join(lines)

    lines.append("")
    total = 0
    for index, item in enumerate(snapshot.queue[:limit], start=1):
        total += item.track.duration or 0
        who = f" — {esc(item.requested_by)}" if item.requested_by else ""
        lines.append(
            f"{index}. {esc(item.track.title)} <i>({fmt_duration(item.track.duration)})</i>{who}"
        )
    if len(snapshot.queue) > limit:
        lines.append(f"… and {len(snapshot.queue) - limit} more")
    if total:
        lines.append(f"\n⏳ Total queued: {fmt_duration(total)}")
    return "\n".join(lines)


def status_text(snapshot: PlayerSnapshot, *, backend: dict[str, object], mode: str) -> str:
    available = bool(backend.get("available"))
    reason = backend.get("reason")
    lines = [
        f"ℹ️ <b>{BRAND} status</b>",
        "",
        f"🎚 Playback mode: <b>{esc(mode)}</b>",
        f"🔌 Backend: <b>{esc(backend.get('name'))}</b>",
        f"{'✅' if available else '⚠️'} Voice-chat capable: "
        f"<b>{'yes' if backend.get('transport_controls') and available else 'no'}</b>",
        f"🎵 Chat state: <b>{snapshot.status.label}</b>",
        f"🔊 Volume: <b>{snapshot.volume}%</b>",
        f"📜 Queued: <b>{snapshot.queue_length}</b>",
    ]
    if reason:
        lines += ["", f"ℹ️ <i>{esc(reason)}</i>"]
    if not snapshot.transport_controls:
        lines += [
            "",
            "<i>Audio mode posts real audio files to this group through the Bot API. "
            "Telegram's own player controls the sound of a delivered file; the bot "
            "controls the queue.</i>",
        ]
    return "\n".join(lines)
