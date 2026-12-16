"""Chat rendering regressions: bubbles grow to fit text and the view follows."""
from __future__ import annotations

import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

from PySide6.QtWidgets import QApplication

from jimmy.config import DEFAULTS, Config
from jimmy.ui.bubble import Bubble
from jimmy.ui.window import JimmyWindow


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _config(tmp_path: Path) -> Config:
    return Config(copy.deepcopy(DEFAULTS), tmp_path / "config.toml")


def _process(app: QApplication, rounds: int = 4) -> None:
    for _ in range(rounds):
        app.processEvents()


def test_long_user_bubble_is_not_clipped() -> None:
    app = _qapp()
    text = "in this open the login page in github"
    bubble = Bubble("user", text)
    bubble.set_max_content_width(378)
    bubble.show()
    _process(app)

    assert bubble.content.width() > 250
    assert bubble.height() >= bubble.sizeHint().height()
    # The old code rendered the first line only; a wrapped bubble is taller
    # than the single-line label height.
    assert bubble.content.height() > bubble.content.fontMetrics().height() * 1.5
    assert (
        bubble.content.heightForWidth(bubble.content.width())
        <= bubble.content.height()
    )
    assert bubble.height() > 60
    bubble.close()


def test_long_assistant_bubble_is_not_clipped() -> None:
    app = _qapp()
    text = (
        "I can do that once a language model is connected. Right now I can still "
        "open apps, search the web, control the PC and clean it up."
    )
    bubble = Bubble("assistant", text)
    bubble.set_max_content_width(378)
    bubble.show()
    _process(app)

    assert bubble.content.width() > 250
    assert bubble.content.height() > 50
    assert (
        bubble.content.heightForWidth(bubble.content.width())
        <= bubble.content.height()
    )
    assert bubble.height() >= bubble.sizeHint().height()
    bubble.close()


def test_chat_scrolls_to_latest_message(tmp_path: Path) -> None:
    app = _qapp()
    window = JimmyWindow(_config(tmp_path))
    window.show_chat()
    _process(app)

    for index in range(6):
        window.add_user_message(f"user message {index} with enough words to wrap")
        window.add_assistant_message(
            "A reasonably long reply that should wrap and take several lines in "
            "the chat viewport without being cut off at the bottom."
        )
        _process(app)

    window._sync_bubble_widths()
    window._scroll_bottom()
    _process(app)

    bar = window.chat_scroll.verticalScrollBar()
    assert bar.maximum() > 0
    assert bar.value() == bar.maximum()

    for index in range(window.chat_layout.count()):
        widget = window.chat_layout.itemAt(index).widget()
        if isinstance(widget, Bubble):
            assert widget.height() + 1 >= widget.sizeHint().height()
            assert (
                widget.content.heightForWidth(widget.content.width())
                <= widget.content.height()
            )
    window.prepare_quit()


def test_task_chat_reopens_and_archives_on_new_task(tmp_path: Path) -> None:
    from jimmy.core.store import Store
    from jimmy.ui import theme

    app = _qapp()
    previous_qss = app.styleSheet()
    app.setStyleSheet(theme.QSS)
    store = Store(tmp_path / "tasks.db")
    session_id = store.save_task_session(
        None,
        "scan my pc for junk",
        [
            {"role": "user", "text": "scan my pc for junk"},
            {"role": "assistant", "text": "Found 2 GB of junk."},
        ],
    )
    sessions = store.list_task_sessions()
    window = JimmyWindow(_config(tmp_path))
    window.show_expanded("tasks")
    _process(app)

    assert window.task_menu.sizeHint().width() <= window.task_menu.width()
    window.set_task_sessions(sessions)
    window.open_task_session(sessions[0])
    _process(app)
    assert len(window.task_history_buttons) == 1
    assert window.task_session_id == session_id
    assert [m["role"] for m in window.task_messages] == ["user", "assistant"]

    window._new_task()
    _process(app)
    assert window.task_messages == []
    assert window.task_session_id is None
    window.prepare_quit()
    store.close()
    app.setStyleSheet(previous_qss)
