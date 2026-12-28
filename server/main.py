import asyncio
import base64
import hmac
import json
import logging
import re
import secrets
import socket
import time
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import parse_qs

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agent_engine import BUILTIN_TOOLS, NativeAgentEngine
from asr_engine import ASREngine
from ble_manager import BLEManager
from config import (
    AUDIO_SAMPLE_RATE,
    BASE_DIR,
    HOST,
    PORT,
    VISION_TRIGGER_KEYWORDS,
)
from mcp_bridge import MCPBridge, load_mcp_config, save_mcp_config
import memory_store
from music_player import ESP32MusicPlayer
from pc_tools import PC_TOOL_SCHEMAS
import storage
from tts_engine import SherpaTTSEngine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("esp32-chatbot-server")

asr_engine = ASREngine()
tts_engine = SherpaTTSEngine()
ble_manager = BLEManager()
mcp_bridge = MCPBridge()
active_esp32_sockets: set[WebSocket] = set()
esp32_ws_lock = asyncio.Lock()


async def broadcast_esp32(payload: dict) -> int:
    text = json.dumps(payload, ensure_ascii=False)
    dead = []
    sent = 0
    for ws in list(active_esp32_sockets):
        try:
            await ws.send_text(text)
            sent += 1
        except Exception:
            dead.append(ws)
    for ws in dead:
        active_esp32_sockets.discard(ws)
    return sent


def _split_tts_sentences(text: str) -> list[str]:
    """Split reply into short natural clauses so the 1st clause plays within ~0.35s."""
    raw_parts = re.split(r"(?<=[。！？!?；;\n])", text.strip())
    chunks: list[str] = []
    for p in raw_parts:
        p = p.strip()
        if not p:
            continue
        # If first chunk is long (>18 chars), split once on comma for ultra-fast first audio
        if not chunks and len(p) > 18:
            sub = re.split(r"(?<=[，,])", p, maxsplit=1)
            for s in sub:
                if s.strip():
                    chunks.append(s.strip())
        elif chunks and len(chunks[-1]) < 6:
            chunks[-1] += p
        else:
            chunks.append(p)
    return chunks or [text.strip()]


async def speak_on_esp32(
    ws: WebSocket,
    reply: str,
    emotion: str = "speaking",
    end_state: str = "idle",
) -> None:
    async with esp32_ws_lock:
        await ws.send_text(json.dumps({"type": "reply_text", "text": reply, "emotion": emotion}, ensure_ascii=False))
        if tts_engine.is_model_present():
            speed = float(storage.load_settings().get("tts_speed", 1.0))
            await ws.send_text(json.dumps({"type": "state", "state": "speaking", "emotion": emotion}, ensure_ascii=False))
            sentences = _split_tts_sentences(reply)
            chunk_size = 2048
            started = False

            # Pipeline: synthesize sentence i+1 in background while streaming sentence i to ESP32
            next_task = asyncio.create_task(
                asyncio.to_thread(tts_engine.synthesize_pcm16, sentences[0], AUDIO_SAMPLE_RATE, speed)
            )
            for idx in range(len(sentences)):
                pcm = await next_task
                if idx + 1 < len(sentences):
                    next_task = asyncio.create_task(
                        asyncio.to_thread(tts_engine.synthesize_pcm16, sentences[idx + 1], AUDIO_SAMPLE_RATE, speed)
                    )
                if not pcm:
                    continue
                if not started:
                    await ws.send_text(json.dumps({"type": "audio_start", "sample_rate": AUDIO_SAMPLE_RATE}))
                    started = True
                for i in range(0, len(pcm), chunk_size):
                    await ws.send_bytes(pcm[i : i + chunk_size])
                    await asyncio.sleep(0.052)

            if started:
                await ws.send_text(json.dumps({"type": "audio_end"}))
        await ws.send_text(json.dumps({"type": "state", "state": end_state, "emotion": emotion}, ensure_ascii=False))


class StreamingESP32Speaker:
    """Streams LLM-generated sentences directly into TTS and ESP32 WebSocket audio."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.queue: asyncio.Queue[Optional[str]] = asyncio.Queue()
        self.has_sentences = False
        self._started_audio = False
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._worker())

    async def push_sentence(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        self.has_sentences = True
        await self.queue.put(clean)

    async def _worker(self) -> None:
        if not tts_engine.is_model_present():
            while True:
                item = await self.queue.get()
                if item is None:
                    break
            return

        speed = float(storage.load_settings().get("tts_speed", 1.0))
        chunk_size = 2048
        while True:
            sentence = await self.queue.get()
            if sentence is None:
                break
            pcm = await asyncio.to_thread(tts_engine.synthesize_pcm16, sentence, AUDIO_SAMPLE_RATE, speed)
            if not pcm:
                continue
            async with esp32_ws_lock:
                if not self._started_audio:
                    await self.ws.send_text(json.dumps({"type": "state", "state": "speaking", "emotion": "speaking"}, ensure_ascii=False))
                    await self.ws.send_text(json.dumps({"type": "audio_start", "sample_rate": AUDIO_SAMPLE_RATE}))
                    self._started_audio = True
                for i in range(0, len(pcm), chunk_size):
                    await self.ws.send_bytes(pcm[i : i + chunk_size])
                    await asyncio.sleep(0.052)

    async def finish(self, full_reply: str, emotion: str, end_state: str) -> None:
        await self.queue.put(None)
        if self._task is not None:
            await self._task
        async with esp32_ws_lock:
            await self.ws.send_text(json.dumps({"type": "reply_text", "text": full_reply, "emotion": emotion}, ensure_ascii=False))
            if self._started_audio:
                await self.ws.send_text(json.dumps({"type": "audio_end"}))
            await self.ws.send_text(json.dumps({"type": "state", "state": end_state, "emotion": emotion}, ensure_ascii=False))

    async def abort(self) -> None:
        await self.queue.put(None)
        if self._task is not None:
            try:
                await self._task
            except (Exception, asyncio.CancelledError):
                pass


music_player = ESP32MusicPlayer(ws_lock=esp32_ws_lock)

agent_engine = NativeAgentEngine(
    mcp_bridge=mcp_bridge,
    ble_manager=ble_manager,
    emotion_cb=lambda emo: broadcast_esp32({"type": "emotion", "emotion": emo}),
    music_player=music_player,
)


async def reminder_scheduler_loop() -> None:
    while True:
        try:
            due_list = memory_store.pop_due_reminders()
            for rem in due_list:
                user_call = str(storage.load_settings().get("user_call_name") or "主人").strip()
                announce = f"{user_call}，提醒时间到了：{rem['title']}！"
                logger.info("Triggering reminder #%s: %s", rem["id"], rem["title"])
                storage.add_message("esp32", "assistant", f"⏰ {announce}", emotion="surprised")
                for ws in list(active_esp32_sockets):
                    try:
                        await speak_on_esp32(ws, announce, emotion="surprised")
                    except Exception:
                        active_esp32_sockets.discard(ws)
        except Exception:
            logger.exception("Reminder scheduler error")
        await asyncio.sleep(5.0)


async def _warmup_voice_engines() -> None:
    try:
        if asr_engine.is_sensevoice_present():
            await asyncio.to_thread(asr_engine._load_sensevoice)
        if tts_engine.is_model_present():
            st = storage.load_settings()
            uc = str(st.get("user_call_name") or "主人").strip()
            bn = str(st.get("bot_name") or "小唛").strip()
            spd = float(st.get("tts_speed", 1.0))
            for phrase in (f"在呢，{uc}请说！", f"在呢，{uc}！", f"我是{bn}，有什么可以帮你的？"):
                await asyncio.to_thread(tts_engine.synthesize_pcm16, phrase, AUDIO_SAMPLE_RATE, spd)
        logger.info("Voice engines warmed up & wake greetings cached!")
        # Pin local Ollama model in GPU VRAM with matching num_ctx=16384 so first turn never stalls
        try:
            import httpx
            st = storage.load_settings()
            ollama_url = str(st.get("ollama_base_url") or "http://127.0.0.1:11434").rstrip("/")
            ollama_model = str(st.get("ollama_model") or "qwen3-vl:8b-instruct")
            async with httpx.AsyncClient(timeout=30.0) as client:
                await client.post(
                    f"{ollama_url}/api/chat",
                    json={
                        "model": ollama_model,
                        "messages": [{"role": "user", "content": "hi"}],
                        "stream": False,
                        "keep_alive": -1,
                        "options": {"num_ctx": 16384, "num_predict": 1},
                    },
                )
            logger.info("Ollama model %s pinned in GPU VRAM (num_ctx=16384, keep_alive=-1)", ollama_model)
        except Exception as exc:
            logger.warning("Ollama warmup skipped: %s", exc)
    except Exception as exc:
        logger.warning("Voice warmup skipped: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await mcp_bridge.start()
    sched_task = asyncio.create_task(reminder_scheduler_loop())
    warmup_task = asyncio.create_task(_warmup_voice_engines())
    try:
        yield
    finally:
        warmup_task.cancel()
        sched_task.cancel()
        await mcp_bridge.close()


app = FastAPI(title="XiaoMai Native Agent + MCP Local Server", lifespan=lifespan)


def ensure_remote_token() -> str:
    """Create a persistent random token used by the ESP32 when connecting through the public tunnel."""
    settings = storage.load_settings()
    token = str(settings.get("remote_token", "")).strip()
    if not token:
        token = secrets.token_urlsafe(24)
        storage.save_settings({"remote_token": token})
    return token


class TunnelGuard:
    """Requests that arrive through Cloudflare Tunnel (they carry Cf-* headers) may ONLY open
    /ws/esp32 with a valid token. The web console and every REST API (including the ones that can
    run shell commands) stay LAN-only."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        via_tunnel = b"cf-connecting-ip" in headers or b"cf-ray" in headers
        if not via_tunnel:
            await self.app(scope, receive, send)
            return

        allowed = False
        if scope["type"] == "websocket" and scope.get("path") == "/ws/esp32":
            expected = str(storage.load_settings().get("remote_token", "")).strip()
            query = parse_qs(scope.get("query_string", b"").decode("utf-8", "ignore"))
            given = (query.get("token") or [""])[0]
            allowed = bool(expected) and hmac.compare_digest(expected, given)

        if allowed:
            await self.app(scope, receive, send)
            return

        logger.warning("Blocked tunnel request: %s %s", scope["type"], scope.get("path"))
        if scope["type"] == "websocket":
            await receive()  # consume websocket.connect
            await send({"type": "websocket.close", "code": 1008})
        else:
            await send({"type": "http.response.start", "status": 403, "headers": [(b"content-type", b"text/plain")]})
            await send({"type": "http.response.body", "body": b"forbidden"})


app.add_middleware(TunnelGuard)
REMOTE_TOKEN = ensure_remote_token()

STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def get_local_lan_ip() -> str:
    try:
        candidates = []
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip.startswith(("127.", "169.254.", "198.18.")):
                continue
            candidates.append(ip)
        for prefix in ("192.168.", "10.", "172."):
            for ip in candidates:
                if ip.startswith(prefix):
                    return ip
        if candidates:
            return candidates[0]
    except Exception:
        pass
    return "127.0.0.1"


def needs_vision(text: str) -> bool:
    return any(kw in text for kw in VISION_TRIGGER_KEYWORDS)


def extract_after_wake_word(text: str) -> tuple[bool, str]:
    settings = storage.load_settings()
    aliases = list(settings.get("wake_words") or [])
    for extra in ("你好小曼", "小曼", "你好小迈", "小迈"):
        if extra not in aliases:
            aliases.append(extra)
    normalized = re.sub(r"[\s，,。\.！!？?、~]+", "", text)
    for alias in aliases:
        if not alias:
            continue
        idx = normalized.find(alias)
        if idx != -1:
            rest = normalized[idx + len(alias) :].strip()
            return True, rest
    return False, text


class SettingsUpdate(BaseModel):
    system_prompt: Optional[str] = None
    user_call_name: Optional[str] = None
    bot_name: Optional[str] = None
    ollama_model: Optional[str] = None
    tts_speed: Optional[float] = None
    wake_words: Optional[list[str]] = None
    wake_active_seconds: Optional[float] = None
    workspace_root: Optional[str] = None
    safety_mode: Optional[str] = None
    max_agent_steps: Optional[int] = None
    dual_brain_enabled: Optional[bool] = None
    deepseek_api_key: Optional[str] = None
    deepseek_base_url: Optional[str] = None
    deepseek_model: Optional[str] = None
    ble_presets: Optional[list[dict]] = None


class MemoryCreateReq(BaseModel):
    content: str
    category: str = "general"
    importance: int = 3


class ReminderCreateReq(BaseModel):
    title: str
    delay_minutes: Optional[float] = None


class BLEConnectReq(BaseModel):
    address: str
    name: str = ""


class BLEWriteReq(BaseModel):
    address: str
    char_uuid: str
    payload: str
    mode: str = "text"


class EmotionReq(BaseModel):
    emotion: str
    label: str = ""


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/health")
async def health():
    ollama_status = await agent_engine.check_health()
    return {
        "status": "ok",
        "lan_ip": get_local_lan_ip(),
        "ws_esp32_url": f"ws://{get_local_lan_ip()}:{PORT}/ws/esp32",
        "esp32_connected": len(active_esp32_sockets),
        "ollama": ollama_status,
        "tts_model_present": tts_engine.is_model_present(),
        "asr_loaded": asr_engine.model is not None,
        "asr_device": asr_engine.device,
        "ble": ble_manager.status(),
        "mcp": mcp_bridge.status(),
        "memory_count": len(memory_store.list_memories(limit=500)),
        "pending_reminders": len(memory_store.list_reminders(status="pending", limit=200)),
    }


@app.get("/api/history")
async def api_history(limit: int = 120, q: str = ""):
    return {"messages": storage.list_messages(limit=limit, query=q)}


@app.delete("/api/history")
async def api_delete_history():
    storage.clear_messages()
    agent_engine.clear_history()
    return {"ok": True}


@app.get("/api/memories")
async def api_list_memories(q: str = ""):
    return {"memories": memory_store.list_memories(query=q, limit=200)}


@app.post("/api/memories")
async def api_add_memory(req: MemoryCreateReq):
    return memory_store.add_memory(req.content, category=req.category, importance=req.importance)


@app.delete("/api/memories/{memory_id}")
async def api_del_memory(memory_id: int):
    return {"ok": memory_store.delete_memory(memory_id)}


@app.get("/api/reminders")
async def api_list_reminders():
    return {"reminders": memory_store.list_reminders(status="all", limit=100)}


@app.post("/api/reminders")
async def api_add_reminder(req: ReminderCreateReq):
    due_at = (time.time() + req.delay_minutes * 60.0) if req.delay_minutes else None
    return memory_store.add_reminder(req.title, due_at=due_at)


@app.post("/api/reminders/{reminder_id}/complete")
async def api_complete_reminder(reminder_id: int):
    return {"ok": memory_store.complete_reminder(reminder_id)}


@app.delete("/api/reminders/{reminder_id}")
async def api_delete_reminder(reminder_id: int):
    return {"ok": memory_store.delete_reminder(reminder_id)}


@app.get("/api/mcp/status")
async def api_mcp_status():
    return {
        "builtin_tools": [
            {"name": t["function"]["name"], "description": t["function"]["description"]}
            for t in BUILTIN_TOOLS
        ],
        "pc_tools": [
            {"name": t["function"]["name"], "description": t["function"]["description"]}
            for t in PC_TOOL_SCHEMAS
        ],
        "mcp": mcp_bridge.status(),
        "config": load_mcp_config(),
    }


@app.get("/api/tool_logs")
async def api_tool_logs(limit: int = 60):
    return {"logs": storage.list_tool_logs(limit=limit)}


@app.delete("/api/tool_logs")
async def api_clear_tool_logs():
    storage.clear_tool_logs()
    return {"ok": True}


@app.post("/api/mcp/config")
async def api_mcp_save_config(cfg: dict):
    saved = save_mcp_config(cfg)
    await mcp_bridge.start()
    return {"ok": True, "config": saved, "mcp": mcp_bridge.status()}


@app.post("/api/mcp/reload")
async def api_mcp_reload():
    await mcp_bridge.start()
    return {"ok": True, "mcp": mcp_bridge.status()}


@app.get("/api/settings")
async def api_get_settings():
    return storage.load_settings()


@app.post("/api/settings")
async def api_save_settings(req: SettingsUpdate):
    return storage.save_settings(req.model_dump(exclude_none=True))


@app.post("/api/esp32/emotion")
async def api_esp32_emotion(req: EmotionReq):
    count = await broadcast_esp32({"type": "emotion", "emotion": req.emotion, "label": req.label})
    return {"ok": True, "sent_to": count}


@app.post("/api/music/play")
async def api_music_play(query: str = "周杰伦 晴天"):
    if not active_esp32_sockets:
        raise HTTPException(status_code=400, detail="当前没有在线的 ESP32")
    try:
        track = await music_player.prepare_track(query)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"搜歌失败：{exc}")
    ws = next(iter(active_esp32_sockets))
    await music_player.start_pending(ws)
    return {"ok": True, "title": track["title"]}


@app.post("/api/music/stop")
async def api_music_stop():
    stopped = await music_player.stop()
    return {"ok": True, "stopped": stopped}


@app.get("/api/ble/status")
async def api_ble_status():
    return ble_manager.status()


@app.post("/api/ble/scan")
async def api_ble_scan(timeout: float = 5.0):
    try:
        devices = await ble_manager.scan(timeout=min(max(timeout, 2.0), 12.0))
        return {"devices": devices}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/ble/connect")
async def api_ble_connect(req: BLEConnectReq):
    try:
        info = await ble_manager.connect(req.address, name=req.name)
        return {"ok": True, "device": info}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/ble/disconnect")
async def api_ble_disconnect(req: BLEConnectReq):
    await ble_manager.disconnect(req.address)
    return {"ok": True}


@app.post("/api/ble/write")
async def api_ble_write(req: BLEWriteReq):
    try:
        return await ble_manager.write(req.address, req.char_uuid, req.payload, mode=req.mode)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/chat")
async def api_chat(
    text: str = Form(...),
    image: Optional[UploadFile] = File(default=None),
):
    img_bytes = await image.read() if image is not None else None
    storage.add_message("web", "user", text + (" [附带图片]" if img_bytes else ""))

    reply, emotion, tool_trace = await agent_engine.run(text, image_bytes=img_bytes, source="web")
    storage.add_message("web", "assistant", reply, emotion=emotion)
    await broadcast_esp32({"type": "emotion", "emotion": emotion})

    wav_b64 = ""
    if tts_engine.is_model_present():
        speed = float(storage.load_settings().get("tts_speed", 1.0))
        wav_bytes = await asyncio.to_thread(tts_engine.synthesize_wav_bytes, reply, speed)
        wav_b64 = base64.b64encode(wav_bytes).decode("ascii")
    return JSONResponse(
        {
            "user_text": text,
            "reply": reply,
            "emotion": emotion,
            "tools_used": tool_trace,
            "audio_wav_b64": wav_b64,
        }
    )


@app.post("/api/voice_chat")
async def api_voice_chat(
    audio: UploadFile = File(...),
    image: Optional[UploadFile] = File(default=None),
):
    wav_bytes = await audio.read()
    img_bytes = await image.read() if image is not None else None
    user_text = await asyncio.to_thread(asr_engine.transcribe_wav_bytes, wav_bytes)
    if not user_text:
        return JSONResponse({"user_text": "", "reply": "没听清楚，请再说一遍。", "audio_wav_b64": ""})

    storage.add_message("web", "user", user_text)
    reply, emotion, tool_trace = await agent_engine.run(user_text, image_bytes=img_bytes, source="web")
    storage.add_message("web", "assistant", reply, emotion=emotion)
    await broadcast_esp32({"type": "emotion", "emotion": emotion})

    wav_b64 = ""
    if tts_engine.is_model_present():
        speed = float(storage.load_settings().get("tts_speed", 1.0))
        out_wav = await asyncio.to_thread(tts_engine.synthesize_wav_bytes, reply, speed)
        wav_b64 = base64.b64encode(out_wav).decode("ascii")
    return JSONResponse(
        {
            "user_text": user_text,
            "reply": reply,
            "emotion": emotion,
            "tools_used": tool_trace,
            "audio_wav_b64": wav_b64,
        }
    )


@app.post("/api/clear")
async def api_clear():
    agent_engine.clear_history()
    return {"ok": True}


@app.websocket("/ws/esp32")
async def ws_esp32(websocket: WebSocket):
    await websocket.accept()
    active_esp32_sockets.add(websocket)
    client = websocket.client
    logger.info("ESP32 connected from %s", client)

    audio_buffer = bytearray()
    audio_sample_rate = AUDIO_SAMPLE_RATE
    audio_force_wake = False
    awake_until = 0.0
    pending_vision_prompt: Optional[str] = None

    async def send_json(payload: dict):
        await websocket.send_text(json.dumps(payload, ensure_ascii=False))

    async def reply_and_speak(user_text: str, image_b64: Optional[str] = None):
        nonlocal awake_until
        storage.add_message("esp32", "user", user_text + (" [摄像头画面]" if image_b64 else ""))
        await send_json({"type": "state", "state": "thinking"})

        async def on_progress_update(status_text: str):
            logger.info("[8B Progress -> ESP32] %s", status_text)
            await speak_on_esp32(websocket, status_text, emotion="thinking", end_state="thinking")

        streamer = StreamingESP32Speaker(websocket)
        streamer.start()
        try:
            reply, emotion, tool_trace = await agent_engine.run(
                user_text,
                image_b64=image_b64,
                source="esp32",
                progress_cb=on_progress_update,
                sentence_cb=streamer.push_sentence,
            )
        except Exception as exc:
            await streamer.abort()
            logger.exception("Agent error")
            await send_json({"type": "error", "message": f"Agent error: {exc}"})
            await send_json({"type": "state", "state": "idle"})
            return

        storage.add_message("esp32", "assistant", reply, emotion=emotion)
        wake_sec = float(storage.load_settings().get("wake_active_seconds", 45.0))
        awake_until = time.monotonic() + wake_sec
        has_music = music_player.has_pending()
        end_st = "speaking" if has_music else "idle"
        if streamer.has_sentences:
            await streamer.finish(reply, emotion, end_state=end_st)
        else:
            await streamer.abort()
            await speak_on_esp32(
                websocket,
                reply,
                emotion=emotion,
                end_state=end_st,
            )
        if has_music:
            await music_player.start_pending(websocket)

    await send_json({"type": "state", "state": "idle", "emotion": "happy"})

    try:
        while True:
            msg = await websocket.receive()
            if msg["type"] == "websocket.disconnect":
                break

            if msg.get("bytes") is not None:
                audio_buffer.extend(msg["bytes"])
                continue

            text_data = msg.get("text")
            if not text_data:
                continue

            try:
                data = json.loads(text_data)
            except json.JSONDecodeError:
                continue

            msg_type = data.get("type")

            if msg_type == "start_audio":
                audio_force_wake = bool(data.get("force", False))
                if music_player.is_playing:
                    if audio_force_wake:
                        # Only physical BUTTON1 press interrupts music playback immediately
                        await music_player.stop()
                    else:
                        # Ignore ambient VAD noise while music is playing so speaker sound doesn't self-kill music
                        continue
                audio_buffer.clear()
                audio_sample_rate = int(data.get("sample_rate", AUDIO_SAMPLE_RATE))
                await send_json({"type": "state", "state": "listening"})

            elif msg_type == "end_audio":
                pcm_snapshot = bytes(audio_buffer)
                audio_buffer.clear()
                logger.info("ESP32 audio received: %d bytes (force=%s)", len(pcm_snapshot), audio_force_wake)

                if len(pcm_snapshot) < 6400:
                    await send_json({"type": "state", "state": "idle"})
                    continue

                await send_json({"type": "state", "state": "thinking"})
                user_text = await asyncio.to_thread(
                    asr_engine.transcribe_pcm16, pcm_snapshot, audio_sample_rate
                )
                logger.info("ESP32 ASR: %s", user_text)
                await send_json({"type": "asr_text", "text": user_text})

                # Ignore empty or punctuation-only noise (e.g. "。")
                if not re.sub(r"[\s，,。\.！!？?、~～…]+", "", user_text):
                    await send_json({"type": "state", "state": "idle"})
                    continue

                is_awake = audio_force_wake or (time.monotonic() < awake_until)
                woke, rest_text = extract_after_wake_word(user_text)

                if not is_awake:
                    if not woke:
                        logger.info("Ignored speech while sleeping (no wake word): %s", user_text)
                        await send_json({"type": "state", "state": "sleep"})
                        continue
                    wake_sec = float(storage.load_settings().get("wake_active_seconds", 45.0))
                    awake_until = time.monotonic() + wake_sec
                    if not rest_text:
                        user_call = str(storage.load_settings().get("user_call_name") or "主人").strip()
                        wake_reply = f"在呢，{user_call}请说！"
                        storage.add_message("esp32", "user", user_text)
                        storage.add_message("esp32", "assistant", wake_reply, emotion="happy")
                        await speak_on_esp32(websocket, wake_reply, emotion="happy")
                        continue
                    user_text = rest_text
                elif woke and rest_text:
                    user_text = rest_text

                if needs_vision(user_text):
                    pending_vision_prompt = user_text
                    await send_json({"type": "capture_image"})
                else:
                    await reply_and_speak(user_text)

            elif msg_type == "image":
                img_b64 = data.get("data", "")
                prompt = data.get("prompt") or pending_vision_prompt or "请用简洁的中文描述画面里有什么。"
                pending_vision_prompt = None
                if not img_b64:
                    await speak_text("没有收到摄像头画面，请检查一下摄像头哦。", emotion="surprised")
                else:
                    await reply_and_speak(prompt, image_b64=img_b64)

            elif msg_type == "image_error":
                err_msg = data.get("message") or "摄像头拍照失败，请检查排线。"
                pending_vision_prompt = None
                logger.warning("ESP32 camera error: %s", err_msg)
                await speak_text(err_msg, emotion="surprised")

            elif msg_type == "text":
                user_text = str(data.get("content", "")).strip()
                if user_text:
                    await reply_and_speak(user_text)

            elif msg_type == "clear_history":
                agent_engine.clear_history()
                await send_json({"type": "info", "message": "history_cleared"})

    except WebSocketDisconnect:
        logger.info("ESP32 disconnected from %s", client)
    finally:
        await music_player.stop()
        active_esp32_sockets.discard(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host=HOST, port=PORT, reload=False)
