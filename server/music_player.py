import asyncio
import json
import logging
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import WebSocket

from config import AUDIO_SAMPLE_RATE, BASE_DIR

logger = logging.getLogger("music-player")

MUSIC_DIR = BASE_DIR / "music"
MUSIC_DIR.mkdir(exist_ok=True)
AUDIO_EXTS = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac")


def _get_ffmpeg_exe() -> str:
    sys_ffmpeg = shutil.which("ffmpeg")
    if sys_ffmpeg:
        return sys_ffmpeg
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise RuntimeError(f"ffmpeg not available: {exc}")


def _search_local_file(query: str) -> Optional[dict[str, Any]]:
    q = query.strip().lower()
    files = [p for p in MUSIC_DIR.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS]
    if not files:
        return None
    if not q or any(k in q for k in ("随便", "一首歌", "放首歌", "来首歌", "放音乐")):
        p = files[0]
        return {"title": p.stem, "source": str(p), "headers": {}, "is_local": True}
    for p in files:
        if q in p.stem.lower() or p.stem.lower() in q:
            return {"title": p.stem, "source": str(p), "headers": {}, "is_local": True}
    return None


def _search_online_sync(query: str) -> Optional[dict[str, Any]]:
    import yt_dlp

    search_term = query.strip()
    if not search_term or search_term in ("音乐", "歌", "一首歌", "随便"):
        search_term = "轻音乐 纯音乐 放松"

    ydl_opts = {
        "format": "bestaudio/best",
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "extract_flat": False,
        "default_search": "ytsearch1",
        "socket_timeout": 12,
    }

    for prefix in ("bilisearch1:", "scsearch1:", "ytsearch1:"):
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(f"{prefix}{search_term}", download=False)
                if not info:
                    continue
                entries = info.get("entries")
                entry = entries[0] if entries else info
                if not entry:
                    continue
                stream_url = entry.get("url")
                if not stream_url and entry.get("formats"):
                    # Pick best audio-only or first playable format
                    fmts = [f for f in entry["formats"] if f.get("url")]
                    audio_fmts = [f for f in fmts if f.get("acodec") not in (None, "none")]
                    stream_url = (audio_fmts[-1] if audio_fmts else fmts[-1])["url"]
                if stream_url:
                    title = str(entry.get("title") or search_term).strip()
                    headers = entry.get("http_headers") or {}
                    logger.info("Resolved online track [%s]: %s", prefix, title)
                    return {
                        "title": title,
                        "source": stream_url,
                        "headers": headers,
                        "is_local": False,
                    }
        except Exception as exc:
            logger.warning("Online music search failed (%s): %s", prefix, exc)
    return None


class ESP32MusicPlayer:
    def __init__(self, ws_lock: asyncio.Lock) -> None:
        self._ws_lock = ws_lock
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self._proc: Optional[subprocess.Popen] = None
        self._pending_track: Optional[dict[str, Any]] = None
        self.current_title: str = ""
        self.is_playing: bool = False

    async def prepare_track(self, query: str) -> dict[str, Any]:
        """Search local folder first, then online via yt-dlp. Stores track as pending."""
        local = _search_local_file(query)
        if local:
            self._pending_track = local
            return local

        online = await asyncio.to_thread(_search_online_sync, query)
        if online:
            self._pending_track = online
            return online

        raise RuntimeError(f"没有找到与“{query}”相关的可播放音乐")

    def has_pending(self) -> bool:
        return self._pending_track is not None

    async def start_pending(self, ws: WebSocket) -> bool:
        track = self._pending_track
        self._pending_track = None
        if not track:
            return False
        await self.stop()
        self._stop_event.clear()
        self.current_title = track["title"]
        self._task = asyncio.create_task(self._stream_worker(ws, track))
        return True

    async def stop(self) -> bool:
        was_active = self.is_playing or (self._task is not None and not self._task.done())
        self._pending_track = None
        self._stop_event.set()
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass
        if self._task is not None and not self._task.done():
            try:
                await asyncio.wait_for(self._task, timeout=2.5)
            except Exception:
                self._task.cancel()
        self._task = None
        self.is_playing = False
        self.current_title = ""
        return was_active

    async def _stream_worker(self, ws: WebSocket, track: dict[str, Any]) -> None:
        ffmpeg = _get_ffmpeg_exe()
        cmd = [ffmpeg, "-loglevel", "error", "-nostdin"]

        headers = track.get("headers") or {}
        if not track.get("is_local") and headers:
            header_lines = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
            cmd.extend(["-headers", header_lines])

        cmd.extend([
            "-i", track["source"],
            "-vn",
            "-af", "volume=0.65",
            "-f", "s16le",
            "-acodec", "pcm_s16le",
            "-ar", str(AUDIO_SAMPLE_RATE),
            "-ac", "1",
            "pipe:1",
        ])

        logger.info("Streaming music to ESP32: %s", track["title"])
        self.is_playing = True
        started_ws_audio = False

        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )

            async with self._ws_lock:
                await ws.send_text(json.dumps({"type": "state", "state": "speaking", "emotion": "happy"}))
                await ws.send_text(json.dumps({"type": "audio_start", "sample_rate": AUDIO_SAMPLE_RATE}))
                started_ws_audio = True

            chunk_size = 2048  # 64ms at 16kHz 16-bit mono
            bytes_per_sec = AUDIO_SAMPLE_RATE * 2
            stream_start = time.monotonic()
            sent_bytes = 0

            while not self._stop_event.is_set():
                chunk = await asyncio.to_thread(self._proc.stdout.read, chunk_size)
                if not chunk:
                    break
                if self._stop_event.is_set():
                    break
                async with self._ws_lock:
                    await ws.send_bytes(chunk)
                sent_bytes += len(chunk)
                # Pace stream slightly ahead of real-time (150ms buffer headroom)
                target_elapsed = (sent_bytes / bytes_per_sec) - 0.15
                actual_elapsed = time.monotonic() - stream_start
                if target_elapsed > actual_elapsed:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=target_elapsed - actual_elapsed)
                        break
                    except asyncio.TimeoutError:
                        pass

        except Exception as exc:
            logger.warning("Music stream ended/error (%s): %s", track["title"], exc)
        finally:
            if self._proc is not None:
                try:
                    self._proc.kill()
                    self._proc.wait(timeout=1.0)
                except Exception:
                    pass
                self._proc = None
            if started_ws_audio:
                try:
                    async with self._ws_lock:
                        await ws.send_text(json.dumps({"type": "audio_end"}))
                        await ws.send_text(json.dumps({"type": "state", "state": "idle", "emotion": "idle"}))
                except Exception:
                    pass
            self.is_playing = False
            self.current_title = ""
            logger.info("Music stream stopped: %s", track["title"])
