import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from config import (
    BASE_DIR,
    OLLAMA_MODEL,
    SYSTEM_PROMPT,
    WAKE_ACTIVE_SECONDS,
    WAKE_WORD_ALIASES,
)

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
SETTINGS_FILE = DATA_DIR / "settings.json"
HISTORY_DB = DATA_DIR / "history.db"

DEFAULT_SETTINGS: dict[str, Any] = {
    "system_prompt": SYSTEM_PROMPT,
    "user_call_name": "主人",
    "bot_name": "小唛",
    "ollama_model": OLLAMA_MODEL,
    "tts_speed": 1.0,
    "wake_words": list(WAKE_WORD_ALIASES),
    "wake_active_seconds": WAKE_ACTIVE_SECONDS,
    "workspace_root": str(Path(__file__).resolve().parent.parent),
    "safety_mode": "auto",  # auto | readonly
    "max_agent_steps": 8,
    "dual_brain_enabled": True,
    "remote_token": "",
    "deepseek_api_key": os.getenv("DEEPSEEK_API_KEY", ""),
    "deepseek_base_url": os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
    "deepseek_model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
    "ble_presets": [
        {
            "name": "示例：打开蓝牙灯",
            "keyword": "开灯",
            "address": "",
            "char_uuid": "",
            "mode": "hex",
            "payload": "01",
        }
    ],
}


def init_db() -> None:
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at REAL NOT NULL,
                source TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                emotion TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tool_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at REAL NOT NULL,
                source TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                args_json TEXT NOT NULL,
                result_preview TEXT NOT NULL,
                duration_ms INTEGER NOT NULL,
                ok INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        conn.commit()


def load_settings() -> dict[str, Any]:
    merged = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                merged.update(saved)
        except Exception:
            pass
    return merged


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    current = load_settings()
    for key in DEFAULT_SETTINGS:
        if key in updates and updates[key] is not None:
            current[key] = updates[key]
    SETTINGS_FILE.write_text(
        json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return current


def add_message(source: str, role: str, content: str, emotion: str = "") -> dict[str, Any]:
    init_db()
    ts = time.time()
    with sqlite3.connect(HISTORY_DB) as conn:
        cur = conn.execute(
            "INSERT INTO messages (created_at, source, role, content, emotion) VALUES (?, ?, ?, ?, ?)",
            (ts, source, role, content, emotion),
        )
        conn.commit()
        msg_id = cur.lastrowid
    return {
        "id": msg_id,
        "created_at": ts,
        "source": source,
        "role": role,
        "content": content,
        "emotion": emotion,
    }


def list_messages(limit: int = 100, query: str = "") -> list[dict[str, Any]]:
    init_db()
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.row_factory = sqlite3.Row
        if query.strip():
            rows = conn.execute(
                "SELECT * FROM messages WHERE content LIKE ? ORDER BY id DESC LIMIT ?",
                (f"%{query.strip()}%", limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM messages ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [dict(r) for r in reversed(rows)]


def clear_messages() -> None:
    init_db()
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.execute("DELETE FROM messages")
        conn.commit()


def add_tool_log(
    source: str,
    tool_name: str,
    args: dict[str, Any],
    result_preview: str,
    duration_ms: int,
    ok: bool = True,
) -> None:
    init_db()
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.execute(
            """
            INSERT INTO tool_logs (created_at, source, tool_name, args_json, result_preview, duration_ms, ok)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                time.time(),
                source,
                tool_name,
                json.dumps(args, ensure_ascii=False)[:600],
                result_preview[:800],
                int(duration_ms),
                1 if ok else 0,
            ),
        )
        conn.commit()


def list_tool_logs(limit: int = 80) -> list[dict[str, Any]]:
    init_db()
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM tool_logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def clear_tool_logs() -> None:
    init_db()
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.execute("DELETE FROM tool_logs")
        conn.commit()


init_db()
