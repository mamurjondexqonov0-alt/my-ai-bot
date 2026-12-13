"""Read-only web service: health probe, status API and a small dashboard.

Hosting needs an HTTP port, and a dashboard makes the real playback mode and the
voice-chat capability visible without opening Telegram.
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse

from ..logging_setup import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..runtime import Runtime

log = get_logger(__name__)


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def render_dashboard(payload: dict[str, Any]) -> str:
    playback = payload.get("playback", {})
    bot = payload.get("bot", {})
    voice = payload.get("voice_chat", {})
    database = payload.get("database", {})
    chats = payload.get("chats", [])

    rows = "".join(
        "<tr>"
        f"<td>{_e(chat.get('title') or chat.get('chat_id'))}</td>"
        f"<td>{_e(chat.get('status'))}</td>"
        f"<td>{_e(chat.get('current') or '—')}</td>"
        f"<td>{_e(chat.get('queue_length'))}</td>"
        f"<td>{_e(chat.get('volume'))}%</td>"
        "</tr>"
        for chat in chats
    ) or "<tr><td colspan='5' class='muted'>No chats yet — add the bot to a group and use /play.</td></tr>"

    voice_badge = "yes" if voice.get("supported") else "no"
    voice_class = "ok" if voice.get("supported") else "warn"

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MUSIC HUB — status</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 32px 20px 60px; background: #0b1020; color: #e8ecf8;
         font: 15px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
  .wrap {{ max-width: 900px; margin: 0 auto; }}
  h1 {{ margin: 0 0 4px; font-size: 26px; letter-spacing: -0.02em; }}
  .sub {{ color: #8f9cc0; margin-bottom: 24px; }}
  .grid {{ display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); margin-bottom: 26px; }}
  .card {{ background: #141b31; border: 1px solid #22304f; border-radius: 14px; padding: 16px 18px; }}
  .card h2 {{ margin: 0 0 8px; font-size: 12px; text-transform: uppercase; letter-spacing: 0.09em; color: #8f9cc0; font-weight: 600; }}
  .card p {{ margin: 0; font-size: 17px; font-weight: 600; }}
  .ok {{ color: #4ade80; }} .warn {{ color: #fbbf24; }} .muted {{ color: #8f9cc0; font-weight: 400; }}
  table {{ width: 100%; border-collapse: collapse; background: #141b31; border: 1px solid #22304f; border-radius: 14px; overflow: hidden; }}
  th, td {{ text-align: left; padding: 11px 14px; border-bottom: 1px solid #22304f; font-size: 14px; }}
  th {{ background: #18213a; color: #a9b6d6; font-size: 12px; text-transform: uppercase; letter-spacing: 0.06em; }}
  tr:last-child td {{ border-bottom: 0; }}
  h3 {{ margin: 26px 0 10px; font-size: 15px; }}
  code {{ background: #1b2440; padding: 1px 6px; border-radius: 6px; font-size: 13px; }}
  .note {{ margin-top: 22px; padding: 14px 16px; border-radius: 12px; background: #141b31; border: 1px solid #22304f; color: #b6c2e0; }}
  a {{ color: #7aa2ff; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>🎧 MUSIC HUB</h1>
  <div class="sub">Telegram group music player — live status · v{_e(payload.get('version'))} · up {_e(payload.get('uptime_seconds'))}s</div>

  <div class="grid">
    <div class="card"><h2>Playback mode</h2><p>{_e(playback.get('mode'))}</p>
      <p class="muted" style="font-size:13px;font-weight:400">backend: {_e(playback.get('backend'))}</p></div>
    <div class="card"><h2>Voice chat streaming</h2><p class="{voice_class}">{voice_badge}</p>
      <p class="muted" style="font-size:13px;font-weight:400">{_e(voice.get('reason'))}</p></div>
    <div class="card"><h2>Telegram bot</h2><p class="{'ok' if bot.get('polling') else 'warn'}">
      {'@' + _e(bot.get('username')) if bot.get('username') else ('configured' if bot.get('configured') else 'no token')}</p>
      <p class="muted" style="font-size:13px;font-weight:400">polling: {_e('yes' if bot.get('polling') else 'no')}</p></div>
    <div class="card"><h2>Database</h2><p>{_e(database.get('chats'))} chat(s)</p>
      <p class="muted" style="font-size:13px;font-weight:400">{_e(database.get('queued_tracks'))} queued track(s)</p></div>
  </div>

  <h3>Active chats</h3>
  <table>
    <thead><tr><th>Chat</th><th>State</th><th>Now playing</th><th>Queue</th><th>Volume</th></tr></thead>
    <tbody>{rows}</tbody>
  </table>

  <div class="note">
    Commands: <code>/start</code> <code>/play &lt;title&gt;</code> <code>/pause</code> <code>/resume</code>
    <code>/skip</code> <code>/stop</code> <code>/queue</code> <code>/volume 1-200</code> <code>/status</code>
    <br>JSON status: <a href="/status">/status</a> · health probe: <a href="/healthz">/healthz</a>
  </div>
</div>
</body>
</html>"""


def create_web_app(runtime: "Runtime") -> FastAPI:
    app = FastAPI(
        title="MUSIC HUB",
        version=runtime.version,
        description="Status endpoints for the MUSIC HUB Telegram music bot.",
    )

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok", "app": "MUSIC HUB"})

    @app.get("/status")
    async def status() -> JSONResponse:
        try:
            return JSONResponse(await runtime.status_payload())
        except Exception:
            log.exception("Failed to build the status payload")
            return JSONResponse({"status": "error"}, status_code=500)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def dashboard() -> HTMLResponse:
        try:
            payload = await runtime.status_payload()
        except Exception:
            log.exception("Failed to render the dashboard")
            payload = {"version": runtime.version, "uptime_seconds": runtime.uptime_seconds}
        return HTMLResponse(render_dashboard(payload))

    return app
