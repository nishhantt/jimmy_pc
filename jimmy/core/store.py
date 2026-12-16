"""SQLite storage for conversation history, notes and reminders."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .. import paths


class Store:
    def __init__(self, path: Path | None = None) -> None:
        paths.ensure_dirs()
        self.path = path or paths.db_path()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    meta TEXT DEFAULT '',
                    created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'reminder',
                    due REAL NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0,
                    created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS learned_intents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phrase TEXT NOT NULL,
                    intent TEXT NOT NULL,
                    args TEXT NOT NULL DEFAULT '{}',
                    confidence REAL NOT NULL DEFAULT 0.8,
                    source TEXT NOT NULL DEFAULT 'teacher',
                    hits INTEGER NOT NULL DEFAULT 0,
                    created REAL NOT NULL,
                    updated REAL NOT NULL,
                    UNIQUE(phrase, intent)
                );
                CREATE TABLE IF NOT EXISTS task_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    messages TEXT NOT NULL DEFAULT '[]',
                    created REAL NOT NULL,
                    updated REAL NOT NULL
                );
                """
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    def add_message(self, role: str, text: str, meta: dict | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO messages(role, text, meta, created) VALUES (?,?,?,?)",
                (role, text, json.dumps(meta or {}), time.time()),
            )
            self._conn.execute(
                "DELETE FROM messages WHERE id NOT IN (SELECT id FROM messages ORDER BY id DESC LIMIT 800)"
            )
            self._conn.commit()

    def recent_messages(self, limit: int = 12) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, text, created FROM messages ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def history_for_llm(self, limit: int = 8) -> list[dict[str, str]]:
        rows = self.recent_messages(limit)
        return [{"role": row["role"], "content": row["text"]} for row in rows if row["role"] in ("user", "assistant")]

    def clear_messages(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM messages")
            self._conn.commit()

    # ------------------------------------------------------------------
    def add_note(self, text: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO notes(text, created) VALUES (?,?)", (text.strip(), time.time())
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def notes(self, limit: int = 30) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text, created FROM notes ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def clear_notes(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM notes")
            self._conn.commit()

    # ------------------------------------------------------------------
    def add_reminder(self, text: str, due: float, kind: str = "reminder") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO reminders(text, kind, due, done, created) VALUES (?,?,?,0,?)",
                (text.strip(), kind, due, time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def due_reminders(self, now: float | None = None) -> list[dict]:
        now = now or time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text, kind, due FROM reminders WHERE done=0 AND due<=? ORDER BY due",
                (now,),
            ).fetchall()
            if rows:
                ids = [row["id"] for row in rows]
                self._conn.executemany(
                    "UPDATE reminders SET done=1 WHERE id=?", [(i,) for i in ids]
                )
                self._conn.commit()
        return [dict(row) for row in rows]

    def list_reminders(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text, kind, due FROM reminders WHERE done=0 ORDER BY due LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def next_reminder(self) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, text, kind, due FROM reminders WHERE done=0 ORDER BY due LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    def pop_next_reminder(self) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, text, kind, due FROM reminders WHERE done=0 ORDER BY due LIMIT 1"
            ).fetchone()
            if row:
                self._conn.execute("UPDATE reminders SET done=1 WHERE id=?", (row["id"],))
                self._conn.commit()
        return dict(row) if row else None

    def cancel_reminder(self, reminder_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM reminders WHERE id=?", (reminder_id,))
            self._conn.commit()

    def cancel_reminders(self, kind: str | None = None, text_prefix: str | None = None) -> int:
        """Delete pending reminders, optionally filtered by kind or text prefix."""
        clauses = ["done=0"]
        params: list[object] = []
        if kind:
            clauses.append("kind=?")
            params.append(kind)
        if text_prefix:
            clauses.append("text LIKE ?")
            params.append(f"{text_prefix}%")
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM reminders WHERE " + " AND ".join(clauses), tuple(params)
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    # ------------------------------------------------------------------
    # Learned intent memory (self-training)
    # ------------------------------------------------------------------
    def remember_intent(
        self,
        phrase: str,
        intent: str,
        args: dict | None = None,
        confidence: float = 0.8,
        source: str = "teacher",
    ) -> bool:
        """Store a validated phrase -> intent example. Returns True if new."""
        phrase = " ".join((phrase or "").split())
        if not phrase or not intent:
            return False
        payload = json.dumps(args or {}, ensure_ascii=False, sort_keys=True)
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM learned_intents WHERE phrase=? AND intent=?",
                (phrase, intent),
            ).fetchone()
            if row:
                self._conn.execute(
                    "UPDATE learned_intents SET args=?, confidence=MAX(confidence,?),"
                    " source=?, updated=? WHERE id=?",
                    (payload, float(confidence), source, now, row["id"]),
                )
                self._conn.commit()
                return False
            self._conn.execute(
                "INSERT INTO learned_intents"
                "(phrase, intent, args, confidence, source, hits, created, updated)"
                " VALUES (?,?,?,?,?,0,?,?)",
                (phrase, intent, payload, float(confidence), source, now, now),
            )
            self._conn.commit()
            return True

    def learned_intents(self, limit: int = 1000) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, phrase, intent, args, confidence, source, hits"
                " FROM learned_intents ORDER BY updated DESC LIMIT ?",
                (limit,),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            try:
                item["args"] = json.loads(item.get("args") or "{}")
            except json.JSONDecodeError:
                item["args"] = {}
            items.append(item)
        return items

    def bump_learned(self, example_id: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE learned_intents SET hits=hits+1, updated=? WHERE id=?",
                (time.time(), example_id),
            )
            self._conn.commit()

    def learned_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM learned_intents").fetchone()
        return int(row["n"] if row else 0)

    def clear_learned(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM learned_intents")
            self._conn.commit()
            return int(cur.rowcount or 0)

    # ------------------------------------------------------------------
    # Task chat sessions (left sidebar memory)
    # ------------------------------------------------------------------
    def save_task_session(self, session_id: int | None, title: str, messages: list[dict]) -> int:
        title = " ".join((title or "Task").split())[:48] or "Task"
        payload = json.dumps(messages or [], ensure_ascii=False)
        now = time.time()
        with self._lock:
            if session_id:
                self._conn.execute(
                    "UPDATE task_sessions SET title=?, messages=?, updated=? WHERE id=?",
                    (title, payload, now, int(session_id)),
                )
                self._conn.commit()
                return int(session_id)
            cur = self._conn.execute(
                "INSERT INTO task_sessions(title, messages, created, updated) VALUES (?,?,?,?)",
                (title, payload, now, now),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_task_sessions(self, limit: int = 12) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, messages, updated FROM task_sessions ORDER BY updated DESC LIMIT ?",
                (limit,),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            try:
                item["messages"] = json.loads(item.get("messages") or "[]")
            except json.JSONDecodeError:
                item["messages"] = []
            items.append(item)
        return items

    def close(self) -> None:
        with self._lock:
            self._conn.close()
