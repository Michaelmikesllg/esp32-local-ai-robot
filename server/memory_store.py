import sqlite3
import time
from datetime import datetime
from typing import Any

from storage import HISTORY_DB


def init_memory_tables() -> None:
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL DEFAULT 'general',
                content TEXT NOT NULL,
                importance INTEGER NOT NULL DEFAULT 3,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                due_at REAL,
                status TEXT NOT NULL DEFAULT 'pending',
                notified INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            )
            """
        )
        conn.commit()


def add_memory(content: str, category: str = "general", importance: int = 3) -> dict[str, Any]:
    init_memory_tables()
    now = time.time()
    importance = max(1, min(5, int(importance)))
    clean = content.strip()
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.row_factory = sqlite3.Row
        existing = conn.execute(
            "SELECT id FROM memories WHERE content = ?", (clean,)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE memories SET category = ?, importance = ?, updated_at = ? WHERE id = ?",
                (category, importance, now, existing["id"]),
            )
            conn.commit()
            mem_id = existing["id"]
        else:
            cur = conn.execute(
                "INSERT INTO memories (category, content, importance, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (category, clean, importance, now, now),
            )
            conn.commit()
            mem_id = cur.lastrowid
    return {
        "id": mem_id,
        "category": category,
        "content": clean,
        "importance": importance,
        "updated_at": now,
    }


def list_memories(query: str = "", limit: int = 50) -> list[dict[str, Any]]:
    init_memory_tables()
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.row_factory = sqlite3.Row
        if query.strip():
            rows = conn.execute(
                "SELECT * FROM memories WHERE content LIKE ? OR category LIKE ? ORDER BY importance DESC, updated_at DESC LIMIT ?",
                (f"%{query.strip()}%", f"%{query.strip()}%", limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM memories ORDER BY importance DESC, updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [dict(r) for r in rows]


def delete_memory(memory_id: int) -> bool:
    init_memory_tables()
    with sqlite3.connect(HISTORY_DB) as conn:
        cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        conn.commit()
        return cur.rowcount > 0


def update_memory(
    memory_id: int,
    content: str,
    category: str | None = None,
    importance: int | None = None,
) -> bool:
    init_memory_tables()
    now = time.time()
    clean = content.strip()
    if not clean:
        return False
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        if not row:
            return False
        new_cat = category if category else row["category"]
        new_imp = max(1, min(5, int(importance))) if importance is not None else row["importance"]
        conn.execute(
            "UPDATE memories SET content = ?, category = ?, importance = ?, updated_at = ? WHERE id = ?",
            (clean, new_cat, new_imp, now, memory_id),
        )
        conn.commit()
        return True


def forget_memory_by_keyword(keyword: str) -> int:
    init_memory_tables()
    with sqlite3.connect(HISTORY_DB) as conn:
        cur = conn.execute("DELETE FROM memories WHERE content LIKE ?", (f"%{keyword.strip()}%",))
        conn.commit()
        return cur.rowcount


def build_memory_context(user_text: str, max_items: int = 12) -> str:
    """Retrieve high-importance + keyword-relevant long-term memories and pending reminders."""
    all_mems = list_memories(limit=60)
    scored: list[tuple[int, dict[str, Any]]] = []
    for m in all_mems:
        score = m["importance"] * 2
        # Boost if any 2-char token overlaps with user text
        content = m["content"]
        for i in range(0, max(0, len(user_text) - 1)):
            tok = user_text[i : i + 2]
            if tok.strip() and tok in content:
                score += 5
                break
        scored.append((score, m))
    scored.sort(key=lambda x: (x[0], x[1]["updated_at"]), reverse=True)
    selected = [m for _, m in scored[:max_items]]

    pending = list_reminders(status="pending", limit=8)

    lines = []
    if selected:
        lines.append("【关于主人的长期记忆】")
        for m in selected:
            lines.append(f"- [{m['category']}] {m['content']}")
    if pending:
        lines.append("【当前待办与提醒】")
        for r in pending:
            due_str = (
                datetime.fromtimestamp(r["due_at"]).strftime("%Y-%m-%d %H:%M")
                if r["due_at"]
                else "无截止时间"
            )
            lines.append(f"- (#{r['id']}) {r['title']} ({due_str})")
    return "\n".join(lines)


def add_reminder(title: str, due_at: float | None = None) -> dict[str, Any]:
    init_memory_tables()
    now = time.time()
    with sqlite3.connect(HISTORY_DB) as conn:
        cur = conn.execute(
            "INSERT INTO reminders (title, due_at, status, notified, created_at) VALUES (?, ?, 'pending', 0, ?)",
            (title.strip(), due_at, now),
        )
        conn.commit()
        rid = cur.lastrowid
    return {
        "id": rid,
        "title": title.strip(),
        "due_at": due_at,
        "status": "pending",
        "notified": 0,
        "created_at": now,
    }


def list_reminders(status: str = "all", limit: int = 50) -> list[dict[str, Any]]:
    init_memory_tables()
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.row_factory = sqlite3.Row
        if status == "all":
            rows = conn.execute(
                "SELECT * FROM reminders ORDER BY status DESC, COALESCE(due_at, 9999999999) ASC LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM reminders WHERE status = ? ORDER BY COALESCE(due_at, 9999999999) ASC LIMIT ?",
                (status, limit),
            ).fetchall()
    return [dict(r) for r in rows]


def complete_reminder(reminder_id: int) -> bool:
    init_memory_tables()
    with sqlite3.connect(HISTORY_DB) as conn:
        cur = conn.execute(
            "UPDATE reminders SET status = 'done', notified = 1 WHERE id = ?",
            (reminder_id,),
        )
        conn.commit()
        return cur.rowcount > 0


def delete_reminder(reminder_id: int) -> bool:
    init_memory_tables()
    with sqlite3.connect(HISTORY_DB) as conn:
        cur = conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        conn.commit()
        return cur.rowcount > 0


def pop_due_reminders() -> list[dict[str, Any]]:
    """Return pending reminders whose due_at has arrived and mark them notified."""
    init_memory_tables()
    now = time.time()
    with sqlite3.connect(HISTORY_DB) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM reminders WHERE status = 'pending' AND notified = 0 AND due_at IS NOT NULL AND due_at <= ?",
            (now,),
        ).fetchall()
        due = [dict(r) for r in rows]
        if due:
            ids = [(r["id"],) for r in due]
            conn.executemany("UPDATE reminders SET notified = 1 WHERE id = ?", ids)
            conn.commit()
    return due


init_memory_tables()
