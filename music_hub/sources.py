"""Free audio source providers.

Two providers are supported, both free and key-less:

``itunes``
    The public iTunes Search API returns a real, directly playable 30-second
    audio preview (``previewUrl``) plus title/artist/artwork metadata.

``youtube``
    ``yt-dlp`` resolves a full-length stream URL for a search query. It needs no
    API key, but YouTube may rate-limit or block datacenter IPs — in that case
    the provider reports the failure and the chain falls through.

No provider simulates audio: a track is only returned when a real media URL was
obtained, and the downloader verifies the bytes with ffprobe before playback.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any, Protocol

import aiohttp

from .config import Config
from .errors import SourceError
from .logging_setup import get_logger
from .models import Track

log = get_logger(__name__)

_USER_AGENT = "MUSIC-HUB/1.0 (+https://github.com/)"
_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_AUDIO_EXT_RE = re.compile(r"\.(mp3|m4a|aac|ogg|opus|wav|flac|webm)(\?.*)?$", re.IGNORECASE)


class AudioSource(Protocol):
    """Resolves a text query into a playable :class:`Track`."""

    name: str

    async def search(self, query: str, limit: int = 1) -> list[Track]: ...

    async def close(self) -> None: ...


class ITunesSource:
    """Public iTunes Search API — free, no API key, returns 30s previews."""

    name = "itunes"
    ENDPOINT = "https://itunes.apple.com/search"

    def __init__(self, config: Config) -> None:
        self._config = config
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=self._config.request_timeout)
            self._session = aiohttp.ClientSession(
                timeout=timeout, headers={"User-Agent": _USER_AGENT}
            )
        return self._session

    async def search(self, query: str, limit: int = 1) -> list[Track]:
        session = await self._get_session()
        params = {
            "term": query,
            "media": "music",
            "entity": "song",
            "limit": str(max(1, min(limit, 10))),
        }
        try:
            async with session.get(self.ENDPOINT, params=params) as response:
                if response.status != 200:
                    raise SourceError(f"iTunes returned HTTP {response.status}")
                payload = await response.json(content_type=None)
        except aiohttp.ClientError as exc:
            raise SourceError(f"iTunes search failed: {exc}") from exc
        except asyncio.TimeoutError as exc:
            raise SourceError("iTunes search timed out") from exc

        tracks: list[Track] = []
        for item in payload.get("results", []):
            preview = item.get("previewUrl")
            title = item.get("trackName")
            if not preview or not title:
                continue
            tracks.append(
                Track(
                    title=title,
                    artist=item.get("artistName"),
                    stream_url=preview,
                    provider=self.name,
                    duration=int((item.get("trackTimeMillis") or 30000) / 1000),
                    webpage_url=item.get("trackViewUrl"),
                    thumbnail=item.get("artworkUrl100"),
                    suggested_filename=_safe_filename(
                        f"{item.get('artistName', 'artist')} - {title}.m4a"
                    ),
                )
            )
        if not tracks:
            raise SourceError(f"No iTunes match for “{query}”")
        return tracks

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()


class YouTubeSource:
    """Full-length audio via ``yt-dlp`` (runs blocking code in a worker thread)."""

    name = "youtube"

    def __init__(self, config: Config) -> None:
        self._config = config

    @staticmethod
    def _import_ytdlp() -> Any:
        try:
            import yt_dlp  # noqa: PLC0415 - optional, imported lazily
        except ImportError as exc:  # pragma: no cover - dependency is pinned
            raise SourceError("yt-dlp is not installed") from exc
        return yt_dlp

    def _search_sync(self, query: str, limit: int) -> list[Track]:
        yt_dlp = self._import_ytdlp()
        base_opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": int(self._config.request_timeout),
            "extract_flat": True,
            "skip_download": True,
        }
        with yt_dlp.YoutubeDL(base_opts) as ydl:
            info = ydl.extract_info(f"ytsearch{max(1, min(limit, 5))}:{query}", download=False)
        entries = [e for e in (info or {}).get("entries", []) if e]
        tracks: list[Track] = []
        for entry in entries:
            video_id = entry.get("id")
            if not video_id:
                continue
            stream = self._resolve_stream(video_id)
            if stream is None:
                continue
            tracks.append(stream)
        if not tracks:
            raise SourceError(f"YouTube returned no playable result for “{query}”")
        return tracks

    def _resolve_stream(self, video_id: str) -> Track | None:
        yt_dlp = self._import_ytdlp()
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "skip_download": True,
            "format": "bestaudio/best",
            "socket_timeout": int(self._config.request_timeout),
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(
                f"https://www.youtube.com/watch?v={video_id}", download=False
            )
        if not info:
            return None
        url = info.get("url")
        if not url:
            formats = [f for f in info.get("formats") or [] if f.get("acodec") not in (None, "none")]
            if not formats:
                return None
            url = formats[-1].get("url")
        if not url:
            return None
        return Track(
            title=info.get("title") or video_id,
            artist=info.get("uploader") or info.get("channel"),
            stream_url=url,
            provider=self.name,
            duration=int(info.get("duration") or 0),
            webpage_url=info.get("webpage_url"),
            thumbnail=info.get("thumbnail"),
            suggested_filename=_safe_filename(f"{info.get('title') or video_id}.m4a"),
        )

    async def search(self, query: str, limit: int = 1) -> list[Track]:
        try:
            return await asyncio.to_thread(self._search_sync, query, limit)
        except SourceError:
            raise
        except Exception as exc:  # yt-dlp raises many different errors
            raise SourceError(f"YouTube search failed: {exc}") from exc

    async def close(self) -> None:  # nothing to release
        return None


class DirectUrlSource:
    """Accepts a direct media URL so users can play their own audio links."""

    name = "direct"

    async def search(self, query: str, limit: int = 1) -> list[Track]:
        candidate = query.strip()
        if not _URL_RE.match(candidate):
            raise SourceError("Not a URL")
        if not _AUDIO_EXT_RE.search(candidate):
            raise SourceError("URL does not point to a supported audio file")
        filename = candidate.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        return [
            Track(
                title=filename or "Direct audio link",
                stream_url=candidate,
                provider=self.name,
                suggested_filename=_safe_filename(filename or "track.m4a"),
            )
        ]

    async def close(self) -> None:
        return None


class SourceChain:
    """Tries each provider in order and returns the first real result."""

    def __init__(self, sources: list[AudioSource]) -> None:
        # An empty chain is legitimate: the dashboard and /status must keep
        # working before any search provider is configured. Only resolving a
        # query fails, and it says so clearly.
        self._sources = list(sources)

    @property
    def sources(self) -> list[AudioSource]:
        """The configured providers, in the order they are tried."""
        return list(self._sources)

    @property
    def providers(self) -> list[str]:
        return [s.name for s in self._sources]

    async def resolve(self, query: str, limit: int = 1) -> list[Track]:
        cleaned = query.strip()
        if not cleaned:
            raise SourceError("Please give me a song title or an audio URL.")
        if not self._sources:
            raise SourceError(
                "No search provider is configured. Set SEARCH_PROVIDERS in the environment."
            )
        failures: list[str] = []
        for source in self._sources:
            try:
                tracks = await source.search(cleaned, limit=limit)
                if tracks:
                    log.info("Resolved %r via %s (%d result(s))", cleaned, source.name, len(tracks))
                    return tracks
            except SourceError as exc:
                failures.append(f"{source.name}: {exc}")
                log.warning("Provider %s could not resolve %r: %s", source.name, cleaned, exc)
            except Exception as exc:  # never let one provider kill the chain
                failures.append(f"{source.name}: unexpected error")
                log.exception("Provider %s crashed for %r", source.name, cleaned)
        detail = "; ".join(failures) if failures else "no providers configured"
        raise SourceError(f"No playable audio found for “{cleaned}” ({detail})")

    async def close(self) -> None:
        for source in self._sources:
            try:
                await source.close()
            except Exception:  # pragma: no cover - best effort shutdown
                log.debug("Failed closing provider %s", source.name, exc_info=True)


def build_chain(config: Config) -> SourceChain:
    registry: dict[str, AudioSource] = {
        "youtube": YouTubeSource(config),
        "itunes": ITunesSource(config),
    }
    ordered = [registry[name] for name in config.search_providers if name in registry]
    ordered.append(DirectUrlSource())
    return SourceChain(ordered)


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip().replace(" ", "_")
    return cleaned[:120] or "track"


class MediaDownloader:
    """Downloads a resolved track to disk and verifies it with ffprobe."""

    def __init__(self, config: Config) -> None:
        self._config = config

    async def fetch(self, track: Track) -> Path:
        target_dir = self._config.download_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(track.stream_url.encode()).hexdigest()[:16]
        name = track.suggested_filename or f"{digest}.m4a"
        destination = target_dir / f"{digest}-{name}"

        if destination.exists() and destination.stat().st_size > 0:
            return destination

        if track.provider == "youtube":
            await self._fetch_with_ytdlp(track, destination)
        else:
            await self._fetch_http(track, destination)

        duration = await probe_duration(destination)
        if duration <= 0:
            destination.unlink(missing_ok=True)
            raise SourceError("Downloaded audio could not be decoded")
        return destination

    async def _fetch_http(self, track: Track, destination: Path) -> None:
        timeout = aiohttp.ClientTimeout(total=max(self._config.request_timeout, 60))
        try:
            async with aiohttp.ClientSession(
                timeout=timeout, headers={"User-Agent": _USER_AGENT}
            ) as session:
                async with session.get(track.stream_url) as response:
                    if response.status != 200:
                        raise SourceError(f"Audio download failed (HTTP {response.status})")
                    tmp = destination.with_suffix(destination.suffix + ".part")
                    with tmp.open("wb") as handle:
                        async for chunk in response.content.iter_chunked(65536):
                            handle.write(chunk)
                    tmp.replace(destination)
        except aiohttp.ClientError as exc:
            raise SourceError(f"Audio download failed: {exc}") from exc
        except asyncio.TimeoutError as exc:
            raise SourceError("Audio download timed out") from exc

    async def _fetch_with_ytdlp(self, track: Track, destination: Path) -> None:
        def _download() -> None:
            import yt_dlp  # noqa: PLC0415

            opts = {
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "format": "bestaudio/best",
                "outtmpl": str(destination.with_suffix("")) + ".%(ext)s",
                "socket_timeout": int(self._config.request_timeout),
                "postprocessors": [
                    {"key": "FFmpegExtractAudio", "preferredcodec": "m4a"}
                ],
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([track.webpage_url or track.stream_url])

        await asyncio.to_thread(_download)
        produced = sorted(
            destination.parent.glob(destination.with_suffix("").name + ".*"),
            key=lambda p: p.stat().st_mtime,
        )
        if not produced:
            raise SourceError("Downloader produced no audio file")
        if produced[-1] != destination:
            shutil.move(str(produced[-1]), destination)


async def probe_duration(path: Path) -> float:
    """Return the real duration in seconds using ffprobe (0.0 when unreadable)."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        log.warning("ffprobe not found; cannot verify %s", path.name)
        return 0.0
    process = await asyncio.create_subprocess_exec(
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        log.warning("ffprobe failed for %s: %s", path.name, stderr.decode()[:200])
        return 0.0
    try:
        payload = json.loads(stdout.decode() or "{}")
        return float(payload["format"]["duration"])
    except (KeyError, ValueError, json.JSONDecodeError):
        return 0.0
