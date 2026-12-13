"""Inline keyboard interface."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from ..models import PlayerSnapshot, PlaybackStatus

# Callback payloads are short and namespaced so they never clash with other bots.
CB_PAUSE = "mh:pause"
CB_RESUME = "mh:resume"
CB_SKIP = "mh:skip"
CB_STOP = "mh:stop"
CB_QUEUE = "mh:queue"
CB_VOL_DOWN = "mh:vol_down"
CB_VOL_UP = "mh:vol_up"
CB_STATUS = "mh:status"
CB_HELP = "mh:help"

ALL_CALLBACKS = (
    CB_PAUSE,
    CB_RESUME,
    CB_SKIP,
    CB_STOP,
    CB_QUEUE,
    CB_VOL_DOWN,
    CB_VOL_UP,
    CB_STATUS,
    CB_HELP,
)


def player_keyboard(snapshot: PlayerSnapshot) -> InlineKeyboardMarkup:
    """Transport row plus the always-useful queue/volume/status row."""
    if snapshot.status is PlaybackStatus.PLAYING:
        transport = [
            InlineKeyboardButton(text="⏸ Pause", callback_data=CB_PAUSE),
            InlineKeyboardButton(text="⏭ Skip", callback_data=CB_SKIP),
            InlineKeyboardButton(text="⏹ Stop", callback_data=CB_STOP),
        ]
    elif snapshot.status is PlaybackStatus.PAUSED:
        transport = [
            InlineKeyboardButton(text="▶️ Resume", callback_data=CB_RESUME),
            InlineKeyboardButton(text="⏭ Skip", callback_data=CB_SKIP),
            InlineKeyboardButton(text="⏹ Stop", callback_data=CB_STOP),
        ]
    else:
        transport = [
            InlineKeyboardButton(text="📜 Queue", callback_data=CB_QUEUE),
            InlineKeyboardButton(text="ℹ️ Status", callback_data=CB_STATUS),
        ]

    return InlineKeyboardMarkup(
        inline_keyboard=[
            transport,
            [
                InlineKeyboardButton(text="📜 Queue", callback_data=CB_QUEUE),
                InlineKeyboardButton(text=f"🔉 {snapshot.volume}%", callback_data=CB_VOL_DOWN),
                InlineKeyboardButton(text="🔊", callback_data=CB_VOL_UP),
            ],
            [InlineKeyboardButton(text="❓ Help", callback_data=CB_HELP)],
        ]
    )


def idle_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📜 Queue", callback_data=CB_QUEUE),
                InlineKeyboardButton(text="ℹ️ Status", callback_data=CB_STATUS),
            ],
            [InlineKeyboardButton(text="❓ Help", callback_data=CB_HELP)],
        ]
    )


def help_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📜 Queue", callback_data=CB_QUEUE),
                InlineKeyboardButton(text="ℹ️ Status", callback_data=CB_STATUS),
            ]
        ]
    )
