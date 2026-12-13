"""Telegram command and callback handlers.

Handlers stay thin: they validate input, call the player manager and render a
message. Domain failures are raised, never swallowed, so the error middleware in
:mod:`music_hub.bot.app` can turn them into one clear Telegram reply.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, Message

from ..errors import InvalidRequestError
from . import keyboards as kb
from . import texts

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..runtime import Runtime

MAX_QUERY_LENGTH = 300


# --------------------------------------------------------------------- helpers
def _requester_name(message: Message) -> str:
    user = message.from_user
    if user is None:
        return "Someone"
    return user.full_name or (user.username or "Someone")


def _chat_title(message: Message) -> str | None:
    return getattr(message.chat, "title", None)


async def _render(callback: CallbackQuery, text: str, markup=None) -> None:
    """Edit the existing message, falling back to a fresh message."""
    message = callback.message
    if isinstance(message, Message):
        try:
            await message.edit_text(text, reply_markup=markup)
            return
        except Exception:  # message unchanged, too old, or not editable
            try:
                await message.answer(text, reply_markup=markup)
                return
            except Exception:
                pass
    if callback.bot is not None:
        await callback.bot.send_message(callback.from_user.id, text, reply_markup=markup)


# -------------------------------------------------------------------- commands
async def cmd_start(message: Message, runtime: "Runtime") -> None:
    snapshot = await runtime.manager.snapshot(message.chat.id)
    await message.answer(
        texts.welcome_text(runtime.bot_username),
        reply_markup=kb.player_keyboard(snapshot),
        disable_web_page_preview=True,
    )


async def cmd_help(message: Message) -> None:
    await message.answer(texts.help_text(), reply_markup=kb.help_keyboard())


async def cmd_play(message: Message, command: CommandObject, runtime: "Runtime") -> None:
    query = (command.args or "").strip()
    if not query:
        await message.answer(
            "🎵 Send a song title after the command, for example:\n"
            "<code>/play Blinding Lights</code>\n"
            "You can also paste a direct audio URL.",
            reply_markup=kb.idle_keyboard(),
        )
        return
    if len(query) > MAX_QUERY_LENGTH:
        raise InvalidRequestError(
            f"That search is too long — keep it under {MAX_QUERY_LENGTH} characters."
        )

    status = await message.answer(f"🔎 Searching for <b>{texts.esc(query)}</b>…")
    result = await runtime.manager.enqueue(
        message.chat.id,
        query,
        requester_name=_requester_name(message),
        requester_id=message.from_user.id if message.from_user else None,
        chat_title=_chat_title(message),
    )
    snapshot = result.snapshot
    if result.started:
        text = texts.now_playing_text(snapshot)
    else:
        text = (
            f"✅ Queued at position <b>{result.position}</b>\n"
            f"🎵 <b>{texts.esc(result.item.track.display)}</b>\n"
            f"📜 {snapshot.queue_length} track(s) waiting"
        )
    try:
        await status.edit_text(text, reply_markup=kb.player_keyboard(snapshot))
    except Exception:
        await message.answer(text, reply_markup=kb.player_keyboard(snapshot))


async def cmd_pause(message: Message, runtime: "Runtime") -> None:
    snapshot = await runtime.manager.pause(message.chat.id)
    await message.answer(
        texts.now_playing_text(snapshot, heading="Paused"),
        reply_markup=kb.player_keyboard(snapshot),
    )


async def cmd_resume(message: Message, runtime: "Runtime") -> None:
    snapshot = await runtime.manager.resume(message.chat.id)
    await message.answer(
        texts.now_playing_text(snapshot, heading="Resumed"),
        reply_markup=kb.player_keyboard(snapshot),
    )


async def cmd_skip(message: Message, runtime: "Runtime") -> None:
    snapshot = await runtime.manager.skip(message.chat.id)
    if snapshot.current is None:
        text = "⏭ Skipped. Nothing left in the queue."
        markup = kb.idle_keyboard()
    else:
        text = texts.now_playing_text(snapshot, heading="Skipped — now playing")
        markup = kb.player_keyboard(snapshot)
    await message.answer(text, reply_markup=markup)


async def cmd_stop(message: Message, runtime: "Runtime") -> None:
    snapshot, removed = await runtime.manager.stop(message.chat.id)
    text = "⏹ <b>Playback stopped</b>\n"
    text += f"🧹 Cleared {removed} track(s) from the queue." if removed else "The queue was empty."
    await message.answer(text, reply_markup=kb.player_keyboard(snapshot))


async def cmd_queue(message: Message, runtime: "Runtime") -> None:
    snapshot = await runtime.manager.snapshot(message.chat.id)
    await message.answer(
        texts.queue_text(snapshot), reply_markup=kb.player_keyboard(snapshot)
    )


async def cmd_volume(message: Message, command: CommandObject, runtime: "Runtime") -> None:
    raw = (command.args or "").strip()
    if not raw:
        snapshot = await runtime.manager.snapshot(message.chat.id)
        await message.answer(
            f"🔊 Volume is <b>{snapshot.volume}%</b>\n"
            "Use <code>/volume 40</code> (1-200) or the buttons below.",
            reply_markup=kb.player_keyboard(snapshot),
        )
        return
    try:
        volume = int(raw.split()[0])
    except (ValueError, IndexError) as exc:
        raise InvalidRequestError("Volume must be a whole number between 1 and 200.") from exc
    snapshot = await runtime.manager.set_volume(message.chat.id, volume)
    await message.answer(
        texts.now_playing_text(snapshot, heading=f"Volume {snapshot.volume}%"),
        reply_markup=kb.player_keyboard(snapshot),
    )


async def cmd_status(message: Message, runtime: "Runtime") -> None:
    snapshot = await runtime.manager.snapshot(message.chat.id)
    report = await runtime.manager.backend_report()
    await message.answer(
        texts.status_text(snapshot, backend=report, mode=runtime.config.resolved_mode()),
        reply_markup=kb.player_keyboard(snapshot),
        disable_web_page_preview=True,
    )


# ------------------------------------------------------------------- callbacks
async def on_callback(callback: CallbackQuery, runtime: "Runtime") -> None:
    data = callback.data or ""
    chat_id = callback.message.chat.id if isinstance(callback.message, Message) else None
    if chat_id is None:
        await callback.answer("This control needs a chat context.", show_alert=True)
        return

    if data == kb.CB_HELP:
        await callback.answer()
        await _render(callback, texts.help_text(), kb.help_keyboard())
        return

    if data == kb.CB_QUEUE:
        snapshot = await runtime.manager.snapshot(chat_id)
        await callback.answer(f"{snapshot.queue_length} track(s) queued")
        await _render(callback, texts.queue_text(snapshot), kb.player_keyboard(snapshot))
        return

    if data == kb.CB_STATUS:
        snapshot = await runtime.manager.snapshot(chat_id)
        report = await runtime.manager.backend_report()
        await callback.answer()
        await _render(
            callback,
            texts.status_text(snapshot, backend=report, mode=runtime.config.resolved_mode()),
            kb.player_keyboard(snapshot),
        )
        return

    if data == kb.CB_PAUSE:
        snapshot = await runtime.manager.pause(chat_id)
        await callback.answer("⏸ Paused")
        await _render(
            callback,
            texts.now_playing_text(snapshot, heading="Paused"),
            kb.player_keyboard(snapshot),
        )
        return

    if data == kb.CB_RESUME:
        snapshot = await runtime.manager.resume(chat_id)
        await callback.answer("▶️ Resumed")
        await _render(
            callback,
            texts.now_playing_text(snapshot, heading="Resumed"),
            kb.player_keyboard(snapshot),
        )
        return

    if data == kb.CB_SKIP:
        snapshot = await runtime.manager.skip(chat_id)
        await callback.answer("⏭ Skipped")
        if snapshot.current is None:
            await _render(
                callback,
                "⏭ Skipped. Nothing left in the queue.",
                kb.idle_keyboard(),
            )
        else:
            await _render(
                callback,
                texts.now_playing_text(snapshot, heading="Skipped — now playing"),
                kb.player_keyboard(snapshot),
            )
        return

    if data == kb.CB_STOP:
        snapshot, removed = await runtime.manager.stop(chat_id)
        await callback.answer("⏹ Stopped")
        text = "⏹ <b>Playback stopped</b>\n"
        text += (
            f"🧹 Cleared {removed} track(s) from the queue."
            if removed
            else "The queue was empty."
        )
        await _render(callback, text, kb.player_keyboard(snapshot))
        return

    if data in (kb.CB_VOL_UP, kb.CB_VOL_DOWN):
        snapshot = await runtime.manager.snapshot(chat_id)
        step = 10 if data == kb.CB_VOL_UP else -10
        snapshot = await runtime.manager.set_volume(chat_id, snapshot.volume + step)
        await callback.answer(f"🔊 {snapshot.volume}%")
        await _render(
            callback,
            texts.now_playing_text(snapshot, heading=f"Volume {snapshot.volume}%"),
            kb.player_keyboard(snapshot),
        )
        return

    await callback.answer("Unknown control.")


def create_router() -> Router:
    """Build a router with every command and callback registered.

    aiogram refuses to attach a single router instance to two dispatchers, so a
    fresh router is built per dispatcher: the running bot creates one and tests
    create their own without touching global state.
    """
    router = Router(name="music_hub")

    router.message.register(cmd_start, CommandStart())
    router.message.register(cmd_help, Command("help"))
    router.message.register(cmd_play, Command("play"))
    router.message.register(cmd_pause, Command("pause"))
    router.message.register(cmd_resume, Command("resume"))
    router.message.register(cmd_skip, Command("skip"))
    router.message.register(cmd_stop, Command("stop"))
    router.message.register(cmd_queue, Command("queue"))
    router.message.register(cmd_volume, Command("volume"))
    router.message.register(cmd_status, Command("status"))
    router.callback_query.register(on_callback, F.data.startswith("mh:"))
    return router
