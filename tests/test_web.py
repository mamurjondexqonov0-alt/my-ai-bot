"""Web service: health probe, status JSON and dashboard."""

from __future__ import annotations

import json

import pytest

from music_hub.web.server import create_web_app

from .test_commands import (  # noqa: F401  (harness re-exported as a fixture)
    GROUP,
    Harness,
    harness,
    send_command,
)


def _endpoint(app, path: str):
    for route in app.routes:
        if getattr(route, "path", None) == path:
            return route.endpoint
    raise AssertionError(f"route {path} is missing")


def _body(response) -> dict:
    raw = getattr(response, "body", None)
    if raw is not None:
        return json.loads(raw)
    return response


async def test_healthz_is_ok(harness: Harness):
    app = create_web_app(harness.runtime)
    payload = _body(await _endpoint(app, "/healthz")())
    assert payload["status"] == "ok"
    assert payload["app"] == "MUSIC HUB"


async def test_status_reports_real_playback_mode(harness: Harness):
    app = create_web_app(harness.runtime)
    payload = _body(await _endpoint(app, "/status")())
    assert payload["playback"]["mode"] == "audio"
    assert payload["playback"]["backend"] == "audio_message"
    # honest capability report: Bot API audio messages cannot stream into a call
    assert payload["voice_chat"]["supported"] is False
    assert "API_ID" in payload["voice_chat"]["requires"]


async def test_status_lists_active_chats(harness: Harness):
    await send_command(harness, "/play track 1")
    app = create_web_app(harness.runtime)
    payload = _body(await _endpoint(app, "/status")())
    assert payload["chats"][0]["chat_id"] == GROUP
    assert payload["chats"][0]["status"] == "playing"
    assert payload["chats"][0]["current"] == "Artist 1 — Track 1"
    assert payload["database"]["queued_tracks"] == 0


async def test_dashboard_renders_status(harness: Harness):
    await send_command(harness, "/play track 1")
    app = create_web_app(harness.runtime)
    response = await _endpoint(app, "/")()
    body = getattr(response, "body", b"")
    html = body.decode() if isinstance(body, bytes) else str(response)
    assert "MUSIC HUB" in html
    assert "audio" in html.lower()
    assert "Group 100" in html


async def test_dashboard_works_without_bot_token(tmp_path):
    """Hosting health must stay meaningful before BOT_TOKEN is configured."""
    from music_hub.config import Config

    config = Config.from_env({"PLAYBACK_MODE": "audio", "LOG_LEVEL": "WARNING"})
    config.ensure_directories()
    from music_hub.db import Database
    from music_hub.player.backends import AudioMessageBackend
    from music_hub.player.manager import PlayerManager
    from music_hub.runtime import Runtime
    from music_hub.sources import SourceChain

    database = await Database(config.database_path).connect()
    backend = AudioMessageBackend(None, None, config)
    manager = PlayerManager(db=database, chain=SourceChain([]), backend=backend, config=config)
    runtime = Runtime(config=config, db=database, chain=SourceChain([]), backend=backend, manager=manager)
    try:
        app = create_web_app(runtime)
        payload = _body(await _endpoint(app, "/status")())
        assert payload["bot"]["configured"] is False
        assert payload["playback"]["available"] is False
        assert payload["voice_chat"]["supported"] is False
        health = _body(await _endpoint(app, "/healthz")())
        assert health["status"] == "ok"
    finally:
        await manager.close()
        await database.close()
