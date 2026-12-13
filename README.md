# MUSIC HUB — Telegram Group Music Player Bot

A self-hosted Telegram bot that plays music in **many groups at once**, each with
its own queue, volume and playback state. Python 3.11+, SQLite, aiogram 3,
inline keyboards, no paid APIs.

> **Honest playback statement (read this first).**
> The Telegram **Bot API cannot join a group voice chat** — that capability does
> not exist for bots. MUSIC HUB therefore ships two real backends:
>
> | Mode | How audio actually plays | Needs a user account? |
> | --- | --- | --- |
> | `audio` (default) | The bot downloads the real audio file and posts it to the group as a Telegram audio message. Telegram's own player plays it. | No |
> | `voice_chat` | Real streaming into the group voice chat through `pytgcalls` (MTProto user session). | Yes — `API_ID`, `API_HASH`, `SESSION_STRING` |
> | `auto` | Picks `voice_chat` when the MTProto values are present, otherwise `audio`. |
>
> In `audio` mode Telegram owns the transport of an already-delivered file, so
> `/pause`, `/resume` and `/volume` cannot be enforced on the stream itself. The
> bot pauses its own pipeline and **says so in the reply** instead of pretending.
> `/skip`, `/stop`, `/queue` and auto-advance always work in both modes.
> Nothing here simulates success: if no provider returns real audio, `/play`
> reports the failure.

## Commands

| Command | What it does |
| --- | --- |
| `/start` | Welcome message, quick instructions and the control keyboard |
| `/play <title or URL>` | Search YouTube/iTunes, download real audio and play or queue it |
| `/pause` | Pause playback |
| `/resume` | Resume playback |
| `/skip` | Skip to the next track in the queue |
| `/stop` | Stop playback and clear the queue |
| `/queue` | Show the current track and what is waiting |
| `/volume <1-200>` | Set the volume for this group |
| `/status` | Playback mode, capabilities and current state |
| `/help` | Full command reference |

Every control is also an inline button (`⏯ ⏭ ⏹ 📜 🔊 ➖ ➕`) attached to the
now-playing message, so nobody has to type commands.

## Quick start

```bash
git clone <your-repo> music-hub && cd music-hub
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # then edit it
# 1. put your @BotFather token in BOT_TOKEN
# 2. leave PLAYBACK_MODE=audio for the zero-account setup

python main.py
```

Open <http://localhost:3000/> for the live dashboard, or `/status` for JSON.

### Telegram setup checklist

1. Create the bot with [@BotFather](https://t.me/BotFather) → copy the token.
2. **Turn off privacy mode** (`/setprivacy` → Disable) or make the bot a group
   admin, otherwise it never sees plain-text messages in groups.
3. Add the bot to a group and send `/start`.
4. If you want `voice_chat` mode, follow the next section.

### Voice-chat mode (optional, still free)

1. Get an app id/hash from <https://my.telegram.org> → *API development tools*.
   This is **not** your account password and you never give it to this bot.
2. Install the extra dependencies (they need a C++ build toolchain and ffmpeg):
   ```bash
   pip install -r requirements-voice.txt
   ```
3. Generate a session string **once, on your own machine**:
   ```bash
   python -m music_hub.voice_login
   ```
   It asks for your phone number and the login code Telegram sends you, then
   prints a `SESSION_STRING`. Store it in `.env`.
4. Set `PLAYBACK_MODE=voice_chat` (or `auto`) and restart.
5. The user account behind the session string must be able to join the group's
   voice chat, and ffmpeg must be installed.

Secrets live only in the environment / `.env` (git-ignored). No token, hash or
session string is ever written to the repository, the logs or a chat message.

## Configuration

All variables are documented in [`.env.example`](.env.example). The important
ones:

| Variable | Default | Purpose |
| --- | --- | --- |
| `BOT_TOKEN` | — | BotFather token (required for the bot; the web page runs without it) |
| `PLAYBACK_MODE` | `auto` | `auto` \| `audio` \| `voice_chat` |
| `API_ID`, `API_HASH`, `SESSION_STRING` | — | MTProto session, voice-chat mode only |
| `SEARCH_PROVIDERS` | `youtube,itunes` | Comma-separated, tried in order, both free |
| `DEFAULT_VOLUME` | `100` | Volume for new groups (1–200) |
| `MAX_QUEUE_SIZE` | `50` | Per-group queue limit |
| `MAX_TRACK_SECONDS` | `900` | Longest track the bot will play |
| `AUTO_ADVANCE` | `true` | Continue with the next track automatically |
| `PORT` | `3000` | Web dashboard / health port |
| `DATABASE_PATH` | `data/music_hub.sqlite3` | SQLite file |
| `DOWNLOAD_DIR` | `data/downloads` | Temporary audio files |

## Docker

```bash
docker build -t music-hub .
docker run -d --name music-hub \
  --env-file .env \
  -p 3000:3000 \
  -v "$PWD/data:/app/data" \
  music-hub
```

The image is Alpine-based, installs ffmpeg (needed by yt-dlp) and runs as an
unprivileged user. The `-v` mount keeps your queue and settings across
restarts.

## HTTP endpoints

| Path | Purpose |
| --- | --- |
| `/` | Dashboard: playback mode, capabilities, active groups |
| `/status` | Same data as JSON |
| `/healthz` | `{"status":"ok"}` for hosting health checks |

The web service starts **even without `BOT_TOKEN`**, so a fresh deployment tells
you exactly what is missing instead of crashing.

## Tests

```bash
python -m pytest -q      # 58 tests, no network, no Telegram, no paid keys
```

The suite drives the **real** aiogram dispatcher with a recording session, so
command routing, keyboards, queue behaviour, auto-advance, per-group isolation
and the web endpoints are all exercised. Source providers, the downloader and
the Telegram session are stubbed; nothing else is.

## Project layout

```
main.py                  # starts the web service + bot polling in one process
music_hub/
  config.py              # env-driven configuration, playback-mode resolution
  db.py                  # SQLite (aiosqlite): chats, queue, playback state
  models.py              # Track, QueueItem, ChatSettings, PlaybackStatus
  errors.py              # domain errors that are safe to show to users
  sources.py             # YouTube (yt-dlp) + iTunes search, real downloads
  player/
    manager.py           # per-chat state machine, queue, auto-advance
    backends.py          # AudioMessageBackend (Bot API) + VoiceChatBackend
  bot/
    handlers.py          # commands + inline callbacks
    keyboards.py         # inline keyboards
    texts.py             # message formatting (HTML-escaped)
    app.py               # dispatcher, error middleware, announcements
  web/server.py          # FastAPI dashboard + /status + /healthz
tests/                   # 58 tests
```

## Hosting notes

- Any container host works: Dockerfile + `PORT` are provided.
- On hosts with ephemeral filesystems (e.g. AppJet Free), the SQLite file is
  wiped on redeploy. Attach a persistent volume/disk for long-lived history.
- Only one instance should run per bot token; long polling and SQLite both
  assume a single writer.

## Security notes

- ⚠️ This repository still contains files from an earlier, unrelated project:
  `app.py` (hardcoded Telegram bot token) and `deploy.sh` (hardcoded Render API
  key), plus `database.json`. **Revoke that token in @BotFather and that Render
  key in the Render dashboard, then delete those files.** MUSIC HUB does not use
  them.
- MUSIC HUB itself never reads secrets from a committed file.
- Downloaded audio is stored under `DOWNLOAD_DIR` and deleted after delivery.
