"""Domain errors.

Every error carries a message that is safe to show to a Telegram user: it never
contains a token, session string or file-system path from the host.
"""

from __future__ import annotations


class MusicHubError(Exception):
    """Base class for all expected MUSIC HUB failures."""

    user_message = "Something went wrong. Please try again."

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail
        super().__init__(detail or self.user_message)

    @property
    def as_user_text(self) -> str:
        return self.detail or self.user_message


class ConfigError(MusicHubError):
    user_message = "The bot is not configured correctly."


class SourceError(MusicHubError):
    """No provider could resolve the query to real audio."""

    user_message = "No playable audio was found for that query."


class PlaybackError(MusicHubError):
    user_message = "Playback failed."


class NothingPlayingError(MusicHubError):
    user_message = "Nothing is playing right now."


class QueueFullError(MusicHubError):
    user_message = "The queue is full."


class InvalidRequestError(MusicHubError):
    """The user sent an argument the bot cannot act on."""

    user_message = "That request is not valid."


class TransportUnsupportedError(MusicHubError):
    """The active backend cannot change an already-started stream."""

    user_message = "This playback mode cannot change the running stream."
