"""Share hub, progress checklist, and opt-in phone notifications."""
from __future__ import annotations

import asyncio
import copy
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import jimmy.app as app_module
import tools.telegram_bridge as telegram_bridge
from jimmy.app import Assistant
from jimmy.config import DEFAULTS, Config
from jimmy.core.actions import ActionResult
from jimmy.core.agent.executor import run_plan
from jimmy.core.agent.planner import Step
from jimmy.ui.steps import StepCard
from jimmy.ui.window import _TABS, JimmyWindow


class FakeStore:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def history_for_llm(self, _limit: int):
        return []

    def add_message(self, role: str, text: str, _extra=None) -> None:
        self.messages.append((role, text))

    def due_reminders(self):
        return []

    def close(self) -> None:
        pass


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _config(tmp_path: Path) -> Config:
    return Config(copy.deepcopy(DEFAULTS), tmp_path / "config.toml")


def test_share_tab_has_clipboard_and_files_and_notify_defaults_off(
    tmp_path: Path,
) -> None:
    app = _qapp()
    window = JimmyWindow(_config(tmp_path))
    window.show_expanded("share")
    app.processEvents()

    assert _TABS["share"] == 2
    assert "files" not in _TABS
    assert window.stack.currentIndex() == 2
    assert window.file_send_button.text() == "Select & Send File to Phone"
    assert window.autocopy.isChecked() is True
    assert not hasattr(window, "clip_labels")
    assert not hasattr(window, "pill_widget")
    assert window.notify_button.isChecked() is False
    window.prepare_quit()


def test_recent_files_are_newest_first(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(telegram_bridge, "DROP_DIR", tmp_path)
    older = tmp_path / "older.zip"
    newer = tmp_path / "newer.jpg"
    older.write_bytes(b"a")
    newer.write_bytes(b"bb")
    os.utime(older, (1000, 1000))
    os.utime(newer, (2000, 2000))

    rows = telegram_bridge.recent_files(5)
    assert [row["name"] for row in rows] == ["newer.jpg", "older.zip"]
    assert rows[0]["size"] == 2


def test_send_document_blocks_files_over_the_bot_limit(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_USER_ID", "42")
    monkeypatch.setattr(telegram_bridge, "MAX_DOCUMENT_BYTES", 10)
    big = tmp_path / "big.zip"
    big.write_bytes(b"x" * 11)

    ok, message = telegram_bridge.send_document(str(big))
    assert ok is False
    assert "50 MB" in message


def test_step_card_renders_pending_running_done_and_failed(tmp_path: Path) -> None:
    _qapp()
    card = StepCard(["Open YouTube", "Search AC/DC", "Play top song"])
    card.set_state(0, "done")
    card.set_state(1, "running")
    card.set_state(2, "failed")

    assert card._labels[0].text().startswith("✓")
    assert card._labels[1].text().startswith(("◐", "◓", "◑", "◒"))
    assert card._labels[2].text().startswith("!")
    card.stop()


def test_executor_reports_each_step(tmp_path: Path) -> None:
    steps = [Step("create_folder", {"path": str(tmp_path / "progress-check")})]
    states: list[tuple[int, str]] = []
    report = run_plan(steps, on_step=lambda index, state: states.append((index, state)))

    assert report.success
    assert states == [(0, "running"), (0, "done")]
    assert (tmp_path / "progress-check").is_dir()


def test_notify_me_and_natural_alert_gating(tmp_path: Path, monkeypatch) -> None:
    _qapp()
    fake_store = FakeStore()
    monkeypatch.setattr(app_module, "Store", lambda: fake_store)
    assistant = Assistant(_config(tmp_path), _qapp())
    calls: list[str] = []
    monkeypatch.setattr(assistant, "_send_phone_alert", calls.append)

    assistant._notify_task_telegram("task", ActionResult(speech="Done."))
    assert calls == []
    assert assistant._task_notify is False

    async def scenario() -> None:
        await assistant.handle_text("notify me")
        await assistant.shutdown()

    asyncio.run(scenario())
    assert assistant._task_notify is True
    assert assistant.window.notify_button.isChecked() is True
    assistant._notify_task_telegram("task", ActionResult(speech='Playing "AC/DC" on YouTube.'))
    assert calls == ['Playing "AC/DC" on YouTube.']
