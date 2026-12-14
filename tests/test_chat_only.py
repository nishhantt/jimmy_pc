"""Chat-only regressions: no voice controls, and replies are always persisted."""
from __future__ import annotations

import asyncio
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

from PySide6.QtWidgets import QApplication

import jimmy.app as app_module
from jimmy.app import Assistant
from jimmy.config import DEFAULTS, Config
from jimmy.ui.window import JimmyWindow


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


class FakeApps:
    pass


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _config(tmp_path: Path) -> Config:
    return Config(copy.deepcopy(DEFAULTS), tmp_path / "config.toml")


def test_window_has_no_voice_controls(tmp_path: Path) -> None:
    _qapp()
    window = JimmyWindow(_config(tmp_path))

    assert not hasattr(window, "mic_button")
    assert "mic_clicked" not in dir(type(window))
    # The old orb/compact pill and its collapse controls are gone.
    assert not hasattr(window, "orb")
    assert not hasattr(window, "collapse_button")

    # These states must render without touching removed mic widgets.
    for state in ("idle", "thinking", "answering", "error"):
        window.set_state(state)
    window.prepare_quit()


def test_hotkey_toggle_opens_and_closes_window(tmp_path: Path) -> None:
    app = _qapp()
    window = JimmyWindow(_config(tmp_path))
    window.hide_chat()
    app.processEvents()
    assert not window.isVisible()

    window.toggle_chat()
    app.processEvents()
    assert window.isVisible()

    window.toggle_chat()
    app.processEvents()
    assert not window.isVisible()

    window.prepare_quit()


def test_hotkey_raises_a_visible_but_unfocused_window(
    tmp_path: Path, monkeypatch
) -> None:
    """The old toggle hid a visible window that was behind another app."""
    app = _qapp()
    window = JimmyWindow(_config(tmp_path))
    window.show_chat()
    app.processEvents()
    assert window.isVisible()

    # Simulate another application having focus while Jimmy stays visible.
    monkeypatch.setattr(window, "isActiveWindow", lambda: False)
    window.toggle_chat()
    app.processEvents()

    assert window.isVisible(), "hotkey must bring Jimmy forward, not hide it"
    window.prepare_quit()


def test_load_history_restores_previous_chat(tmp_path: Path) -> None:
    app = _qapp()
    window = JimmyWindow(_config(tmp_path))
    window.load_history(
        [
            {"role": "user", "text": "hello from yesterday"},
            {"role": "assistant", "text": "welcome back"},
        ]
    )
    app.processEvents()

    from jimmy.ui.bubble import Bubble

    bubbles = [
        window.chat_layout.itemAt(i).widget()
        for i in range(window.chat_layout.count())
        if isinstance(window.chat_layout.itemAt(i).widget(), Bubble)
    ]
    assert len(bubbles) == 2
    assert bubbles[0].role == "user"
    assert bubbles[1].role == "assistant"
    window.prepare_quit()


def test_chat_commands_work_and_are_persisted(tmp_path: Path, monkeypatch) -> None:
    _qapp()
    fake_store = FakeStore()
    monkeypatch.setattr(app_module, "Store", lambda: fake_store)
    monkeypatch.setattr(app_module, "AppCatalog", lambda: FakeApps())

    assistant = Assistant(_config(tmp_path), _qapp())
    assert not hasattr(assistant, "stt")
    assert not hasattr(assistant, "tts")
    assert not hasattr(assistant, "recorder")
    assert not hasattr(assistant, "wake")

    async def scenario() -> None:
        await assistant.handle_text("what is the time")
        await assistant.handle_text("mute yourself")
        await assistant.shutdown()

    asyncio.run(scenario())

    assert assistant.state == "idle"
    assert len(fake_store.messages) == 4
    assert fake_store.messages[0] == ("user", "what is the time")
    assert fake_store.messages[1][0] == "assistant"
    assert fake_store.messages[2] == ("user", "mute yourself")
    assert fake_store.messages[3][0] == "assistant"
    assert "chat-only" in fake_store.messages[3][1].lower()
