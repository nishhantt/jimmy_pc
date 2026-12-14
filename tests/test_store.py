from __future__ import annotations

import time
from pathlib import Path

from jimmy.core.store import Store


def test_notes_roundtrip(tmp_path: Path) -> None:
    store = Store(tmp_path / "jimmy.db")
    try:
        store.add_note("buy milk")
        notes = store.notes()
        assert len(notes) == 1
        assert notes[0]["text"] == "buy milk"
        store.clear_notes()
        assert store.notes() == []
    finally:
        store.close()


def test_reminders_become_due(tmp_path: Path) -> None:
    store = Store(tmp_path / "jimmy.db")
    try:
        past = time.time() - 5
        future = time.time() + 3600
        store.add_reminder("stretch", past, "reminder")
        store.add_reminder("later", future, "reminder")

        due = store.due_reminders()
        assert [row["text"] for row in due] == ["stretch"]

        # Due reminders are marked done and not returned twice.
        assert store.due_reminders() == []
        upcoming = store.list_reminders()
        assert [row["text"] for row in upcoming] == ["later"]
    finally:
        store.close()


def test_history_trimming(tmp_path: Path) -> None:
    store = Store(tmp_path / "jimmy.db")
    try:
        store.add_message("user", "hello")
        store.add_message("assistant", "hi")
        history = store.history_for_llm()
        assert history == [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ]
    finally:
        store.close()
