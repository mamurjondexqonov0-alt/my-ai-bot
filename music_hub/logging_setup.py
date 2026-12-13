"""Logging configuration.

A single ``configure_logging`` entry point keeps the format identical for the
bot, the web service and the CLI scripts. Secrets are never passed to a logger;
``redact`` is available for the rare case where a token could appear in a URL.
"""

from __future__ import annotations

import logging
import re
import sys

_TOKEN_PATTERNS = (
    re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{30,}\b"),  # bot token
    re.compile(r"(api_hash=)[A-Za-z0-9]{16,}", re.IGNORECASE),
)

_CONFIGURED = False


def redact(text: str) -> str:
    """Return ``text`` with token-like substrings masked."""
    for pattern in _TOKEN_PATTERNS:
        text = pattern.sub(lambda m: (m.group(1) if m.groups() else "") + "***", text)
    return text


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:  # noqa: D102
        return redact(super().format(record))


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging once, writing to stdout for container logs."""
    global _CONFIGURED
    if _CONFIGURED:
        logging.getLogger().setLevel(level.upper())
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        _RedactingFormatter(
            fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        ),
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
