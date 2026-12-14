"""End-to-end web commands: browser choice, pages, and follow-up context."""
from __future__ import annotations

import asyncio
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

from PySide6.QtWidgets import QApplication

import jimmy.app as app_module
import jimmy.core.actions as actions_module
from jimmy.app import Assistant
from jimmy.config import DEFAULTS, Config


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


def test_browser_pages_and_follow_up_context(tmp_path: Path, monkeypatch) -> None:
    _qapp()
    fake_store = FakeStore()
    monkeypatch.setattr(app_module, "Store", lambda: fake_store)

    opened: list[tuple[str, str, str]] = []

    def fake_open(self, name: str):
        target = self.resolve(name)
        opened.append(("app", name, target.kind))
        return True, f"Opening {target.display}.", target

    def fake_open_in_browser(self, url: str, browser: str) -> bool:
        opened.append(("browser", url, browser))
        return True

    def fake_open_url(url: str) -> bool:
        opened.append(("url", url, "default"))
        return True

    monkeypatch.setattr(app_module.AppCatalog, "open", fake_open)
    monkeypatch.setattr(app_module.AppCatalog, "open_in_browser", fake_open_in_browser)
    monkeypatch.setattr(actions_module.system, "open_url", fake_open_url)

    assistant = Assistant(_config(tmp_path), _qapp())

    async def scenario() -> None:
        await assistant.handle_text("open youtube in chrome")
        await assistant.handle_text("open github")
        await assistant.handle_text("in this open the login page")
        await assistant.handle_text("open the login page")
        await assistant.shutdown()

    asyncio.run(scenario())

    assert opened[0] == ("browser", "https://www.youtube.com", "chrome")
    assert opened[1] == ("app", "github", "url")
    assert opened[2] == ("url", "https://github.com/login", "default")
    # The last opened site is remembered for later page requests.
    assert opened[3] == ("url", "https://github.com/login", "default")

    replies = [text for role, text in fake_store.messages if role == "assistant"]
    assert "Chrome" in replies[0]
    assert "login" in replies[2]
    assert "login" in replies[3]


def test_open_page_without_context_asks_for_site(tmp_path: Path, monkeypatch) -> None:
    _qapp()
    fake_store = FakeStore()
    monkeypatch.setattr(app_module, "Store", lambda: fake_store)
    monkeypatch.setattr(actions_module.system, "open_url", lambda url: True)

    assistant = Assistant(_config(tmp_path), _qapp())

    async def scenario() -> None:
        await assistant.handle_text("open the login page")
        await assistant.shutdown()

    asyncio.run(scenario())

    assistant_message = fake_store.messages[-1]
    assert assistant_message[0] == "assistant"
    assert "Which website" in assistant_message[1]


def test_open_in_browser_helper_launches_executable(monkeypatch) -> None:
    from jimmy.core.apps import AppCatalog

    calls: list[list[str]] = []

    def fake_popen(argv, **_kwargs):
        calls.append(list(argv))
        return object()

    monkeypatch.setattr("jimmy.core.apps.shutil.which", lambda name: "C:\\chrome.exe")
    monkeypatch.setattr("jimmy.core.apps.subprocess.Popen", fake_popen)
    monkeypatch.setattr("jimmy.core.apps.os.path.exists", lambda _path: True)

    catalog = AppCatalog()
    assert catalog.open_in_browser("https://example.com", "chrome")
    assert calls == [["C:\\chrome.exe", "https://example.com"]]
    assert not catalog.open_in_browser("https://example.com", "notabrowser")
