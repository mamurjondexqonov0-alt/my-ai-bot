"""Bot wiring: dispatcher, error middleware, announcements and polling."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.types import CallbackQuery, Message

from ..errors import MusicHubError
from ..logging_setup import get_logger
from ..player.manager import EVENT_FAILED, EVENT_FINISHED, EVENT_STARTED
from ..models import PlayerSnapshot
from . import keyboards as kb
from . import texts
from .handlers import create_router

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..runtime import Runtime

log = get_logger(__name__)

GENERIC_ERROR = (
    "⚠️ Something went wrong while handling that request. "
    "Please try again in a moment."
)


async def _reply_error(event: Message | CallbackQuery, text: str) -> None:
    try:
        if isinstance(event, CallbackQuery):
            await event.answer(text[:190], show_alert=True)
        else:
            await event.answer(text)
    except Exception:  # pragma: no cover - the reply itself failed
        log.debug("Could not deliver an error message", exc_info=True)


class ErrorMiddleware(BaseMiddleware):
    """Convert expected and unexpected failures into one clear reply."""

    async def __call__(self, handler, event, data):  # type: ignore[override]
        try:
            return await handler(event, data)
        except MusicHubError as exc:
            log.info("Handled domain error: %s", exc)
            await _reply_error(event, f"⚠️ {exc.as_user_text}")
        except Exception:
            log.exception("Unhandled error while processing an update")
            await _reply_error(event, GENERIC_ERROR)


def build_dispatcher(runtime: "Runtime") -> Dispatcher:
    """Create a dispatcher with the runtime injected into every handler."""
    dispatcher = Dispatcher()
    dispatcher["runtime"] = runtime
    dispatcher.message.outer_middleware(ErrorMiddleware())
    dispatcher.callback_query.outer_middleware(ErrorMiddleware())
    dispatcher.include_router(create_router())
    return dispatcher


def make_announcer(runtime: "Runtime"):
    """Announcement callback used for automatic queue progression."""

    async def announce(chat_id: int, event: str, snapshot: PlayerSnapshot) -> None:
        bot = runtime.bot
        if bot is None:
            return
        if event == EVENT_STARTED:
            await bot.send_message(
                chat_id,
                texts.now_playing_text(snapshot, heading="Now playing"),
                reply_markup=kb.player_keyboard(snapshot),
                disable_web_page_preview=True,
            )
        elif event == EVENT_FINISHED:
            await bot.send_message(
                chat_id,
                "⏹ <b>Queue finished</b>\nAdd another song with /play.",
                reply_markup=kb.idle_keyboard(),
            )
        elif event == EVENT_FAILED:
            await bot.send_message(
                chat_id,
                "⚠️ <b>Could not start the next track</b>\n"
                f"ℹ️ {texts.esc(snapshot.note or 'The audio source refused the request.')}",
                reply_markup=kb.idle_keyboard(),
            )

    return announce


async def run_bot(runtime: "Runtime") -> None:
    """Poll Telegram until cancelled. Never raises for a missing token."""
    bot = runtime.bot
    if bot is None:
        log.warning("BOT_TOKEN is not set — the Telegram bot will not start")
        return
    dispatcher = build_dispatcher(runtime)
    try:
        me: Any = await bot.get_me()
        runtime.bot_username = getattr(me, "username", None)
        runtime.polling = True
        log.info("MUSIC HUB is running as @%s", runtime.bot_username)
        try:
            await bot.delete_webhook(drop_pending_updates=True)
        except Exception:
            log.debug("delete_webhook failed; continuing with long polling", exc_info=True)
        await dispatcher.start_polling(bot, handle_signals=False, polling_timeout=30)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("Telegram polling stopped")
    finally:
        runtime.polling = False
