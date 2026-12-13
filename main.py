"""MUSIC HUB entry point.

Runs the Telegram bot (long polling) and the status web service in one process.
The web service starts even without a bot token so hosting health checks and the
dashboard stay available and show exactly what is missing.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys

import uvicorn

from music_hub.config import Config
from music_hub.errors import ConfigError
from music_hub.logging_setup import configure_logging, get_logger
from music_hub.runtime import build_runtime
from music_hub.web.server import create_web_app

log = get_logger(__name__)


async def serve(config: Config) -> int:
    runtime = await build_runtime(config)
    web_app = create_web_app(runtime)
    server = uvicorn.Server(
        uvicorn.Config(
            web_app,
            host=config.web_host,
            port=config.port,
            log_level="warning",
            access_log=False,
            timeout_keep_alive=15,
        )
    )

    tasks: list[asyncio.Task[None]] = [
        asyncio.create_task(server.serve(), name="web"),
    ]
    if runtime.bot is not None:
        from music_hub.bot.app import run_bot

        tasks.append(asyncio.create_task(run_bot(runtime), name="bot"))
    else:
        log.warning(
            "BOT_TOKEN is not set: the web status page is running, but Telegram "
            "commands are disabled until the token is configured."
        )

    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            exc = task.exception()
            if exc is not None:
                log.error("Task %s stopped: %s", task.get_name(), exc)
        for task in pending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    finally:
        await runtime.close()
    return 0


def main() -> int:
    try:
        config = Config.from_env()
    except ConfigError as exc:
        configure_logging("INFO")
        log.error("Configuration error: %s", exc.as_user_text)
        return 2
    configure_logging(config.log_level)
    log.info("Starting MUSIC HUB (playback mode: %s)", config.resolved_mode())
    try:
        return asyncio.run(serve(config))
    except KeyboardInterrupt:  # pragma: no cover - interactive shutdown
        log.info("MUSIC HUB stopped")
        return 0


if __name__ == "__main__":
    sys.exit(main())
