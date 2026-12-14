"""Broad audit: every route, action handler, and browser/page variant.

These tests deliberately exercise the dispatcher rather than just the regexes so
that a missing or broken ``_do_*`` handler fails the suite.
"""
from __future__ import annotations

import asyncio
import copy
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import jimmy.core.actions as actions_module
from jimmy.config import DEFAULTS, Config
from jimmy.core.actions import ActionRunner, ActionResult
from jimmy.core.models import Intent
from jimmy.core.router import route


# ---------------------------------------------------------------------------
# Router behaviour
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected,args",
    [
        # Browser choice, pages, and contextual follow-ups.
        ("open spotify in chrome", "open_url", {"url": "https://open.spotify.com", "browser": "chrome"}),
        ("open discord in edge", "open_url", {"url": "https://discord.com/app", "browser": "edge"}),
        ("open notepad in chrome", "open_app", {"name": "notepad"}),
        ("open github pages", "open_url", {"url": "https://pages.github.com"}),
        ("open youtube studio", "open_url", {"url": "https://studio.youtube.com"}),
        ("open studio in youtube", "open_url", {"url": "https://studio.youtube.com"}),
        ("open history in youtube", "open_url", {"url": "https://www.youtube.com/feed/history"}),
        ("open youtube music", "open_url", {"url": "https://music.youtube.com"}),
        ("open youtube shorts", "open_url", {"url": "https://www.youtube.com/shorts"}),
        ("open chrome history", "open_url", {"url": "chrome://history"}),
        ("open chrome settings", "open_url", {"url": "chrome://settings"}),
        ("open edge downloads", "open_url", {"url": "edge://downloads"}),
        ("open downloads in chrome", "open_url", {"url": "chrome://downloads", "browser": "chrome"}),
        ("open docs in google", "open_url", {"url": "https://docs.google.com"}),
        ("open history in firefox", "open_app", {"name": "firefox"}),
        # Tabs and private windows.
        ("open a new tab", "new_tab", {}),
        ("open new tab in chrome", "open_app", {"name": "chrome"}),
        ("close the current tab", "close_tab", {}),
        ("open incognito window", "private_window", {}),
        ("open a private window in edge", "private_window", {"browser": "edge"}),
        # Folders and network settings.
        ("open downloads in explorer", "open_app", {"name": "downloads"}),
        ("turn on wifi", "open_app", {"name": "wifi"}),
        ("turn off bluetooth", "open_app", {"name": "bluetooth"}),
        # Relative levels and media semantics.
        ("max volume", "volume_set", {"level": 100}),
        ("half volume", "volume_set", {"level": 50}),
        ("increase volume by 15", "volume_change", {"delta": 15}),
        ("lower volume by 30", "volume_change", {"delta": -30}),
        ("toggle mute", "volume_toggle", {}),
        ("increase brightness by 20", "brightness_change", {"delta": 20}),
        ("decrease brightness by 5", "brightness_change", {"delta": -5}),
        ("pause music", "media_playpause", {}),
        ("stop the music", "media_stop", {}),
        # Search variants.
        ("web search for elon musk", "web_search", {"query": "elon musk"}),
        ("search lofi on google", "google", {"query": "lofi"}),
        ("search for cats on google", "google", {"query": "cats"}),
        (
            "open youtube in chrome and search for lofi",
            "open_url",
            {"url": "https://www.youtube.com/results?search_query=lofi", "browser": "chrome"},
        ),
        (
            "open gmail and search for invoice",
            "open_url",
            {"url": "https://mail.google.com/mail/u/0/#search/invoice"},
        ),
        ("open chrome and search for flights to delhi", "google", {"query": "flights to delhi"}),
        # Health is not cleanup.
        ("check my pc health", "health", {}),
        # Typos and natural play/search phrasing.
        ("plya latest hindi song on youtube", "youtube", {"query": "latest hindi song", "autoplay": True}),
        ("opne youtube and play latest hindi song", "youtube", {"query": "latest hindi song", "autoplay": True}),
        ("play latest hindi song", "youtube", {"query": "latest hindi song", "autoplay": True}),
        ("latest hindi song play on youtube", "youtube", {"query": "latest hindi song", "autoplay": True}),
        ("plz play latest hindi song on yt", "youtube", {"query": "latest hindi song", "autoplay": True}),
        ("serach for latest hindi song", "web_search", {"query": "latest hindi song"}),
        ("opne chrome", "open_app", {"name": "chrome"}),
        ("open youtube and search for music", "open_url", {"url": "https://www.youtube.com/results?search_query=music"}),
        # Local files: a file name must open the file, not become a website.
        ("open budget.xlsx", "open_file", {"query": "budget.xlsx"}),
        ("open the file report.pdf", "open_file", {"query": "report.pdf"}),
        # Windows settings aliases and folder shortcuts.
        ("open windows settings", "open_app", {"name": "windows settings"}),
        ("open bluetooth settings", "open_app", {"name": "bluetooth settings"}),
        ("open wifi settings", "open_app", {"name": "wifi settings"}),
        ("open recent files", "open_app", {"name": "recent files"}),
        # Relative brightness phrasing.
        ("max brightness", "brightness_set", {"level": 100}),
        ("half brightness", "brightness_set", {"level": 50}),
        ("turn brightness up", "brightness_up", {}),
        ("turn brightness down", "brightness_down", {}),
        # Pronouns and repetition must not become web searches.
        ("play that", "media_playpause", {}),
        ("play that again", "media_playpause", {}),
        ("do it again", "repeat", {}),
        ("minimize all windows", "show_desktop", {}),
        ("minimise windows", "show_desktop", {}),
        ("private window", "private_window", {}),
        ("incognito mode", "private_window", {}),
        # Real machine facts and local file shortcuts.
        ("how much battery", "battery_status", {}),
        ("am i connected to wifi", "network_status", {}),
        ("open last downloaded file", "latest_download", {"action": "open"}),
        ("show my recent downloads", "latest_download", {"action": "list"}),
        ("search my files for budget", "find_file", {"query": "budget"}),
        # Active-window management uses real Windows shortcuts.
        ("minimize this window", "minimize_window", {}),
        ("maximize window", "maximize_window", {}),
        ("switch window", "switch_window", {"reverse": False}),
        ("previous window", "switch_window", {"reverse": True}),
        ("task view", "task_view", {}),
        ("show all windows", "task_view", {}),
        # Unsafe or unavailable actions stay honest.
        ("close this window", "unsupported", {"kind": "close_window"}),
        ("cpu temperature", "unsupported", {"kind": "temperature"}),
        # Scheduled power and screen-off actions are real Windows commands.
        ("shut down in 10 minutes", "shutdown", {"seconds": 600}),
        ("restart in 5 minutes", "restart", {"seconds": 300}),
        ("hibernate", "sleep", {"hibernate": True}),
        ("turn off the screen", "screen_off", {}),
        # Reconnecting Wi-Fi opens the real Windows Wi-Fi page.
        ("restart wifi", "open_app", {"name": "wifi"}),
        ("open default browser", "open_app", {"name": "default browser"}),
        # Display settings open the right page instead of chatting about it.
        ("turn on night light", "open_app", {"name": "night light"}),
        ("enable dark mode", "open_app", {"name": "dark mode"}),
        ("open screenshots", "open_app", {"name": "screenshot"}),
        # Alarms and folders are real local actions.
        ("set an alarm at 7 am", "reminder_add", {"text": "alarm at 7 am"}),
        (
            "create a folder called test on my desktop",
            "create_folder",
            {"name": "test", "location": "desktop"},
        ),
        # Machine facts come from the machine, not a model guess.
        ("what is my ip address", "ip_address", {}),
        ("show my ip", "ip_address", {}),
        ("what is my wifi password", "unsupported", {"kind": "wifi_password"}),
        ("summarize this page", "unsupported", {"kind": "page_summary"}),
        # Translation is a real language task, handled by chat.
        ("translate hello to hindi", "chat", {"text": "translate hello to hindi"}),
        # Honest refusals instead of hallucinated actions.
        ("send an email to john", "unsupported", {"kind": "message"}),
        ("delete system32", "unsupported", {"kind": "delete"}),
        ("schedule a meeting tomorrow", "unsupported", {"kind": "calendar"}),
        ("print this page", "unsupported", {"kind": "print"}),
        ("scan a document", "unsupported", {"kind": "scan"}),
        ("record my screen", "unsupported", {"kind": "record"}),
        # File management is routed deterministically, not to the clipboard.
        ("copy budget.xlsx to desktop", "copy_file", {"source": "budget.xlsx", "destination": "desktop"}),
        ("move report.pdf to documents", "move_file", {"source": "report.pdf", "destination": "documents"}),
        ("rename budget.xlsx to report.xlsx", "rename_file", {"source": "budget.xlsx", "new_name": "report.xlsx"}),
        ("copy hello world", "clipboard_copy", {"text": "hello world"}),
    ],
)
def test_audited_routes(text: str, expected: str, args: dict) -> None:
    intent = route(text)
    assert intent.name == expected, (text, intent)
    for key, value in args.items():
        assert intent.args.get(key) == value, (text, intent.args)


@pytest.mark.parametrize(
    "text,context",
    [
        ("open this page in edge", {"context_site": "github", "context_url": "https://github.com/login"}),
        ("open this in firefox", {"context_site": "github", "context_url": "https://github.com/a/b"}),
        ("open this page", {"context_site": "github", "context_url": "https://github.com/issues"}),
        (
            "open the page in this",
            {"context_site": "github", "context_url": "https://github.com/issues"},
        ),
    ],
)
def test_context_follow_up_opens_exact_last_url(text: str, context: dict) -> None:
    intent = route(text, **context)
    assert intent.name == "open_url"
    assert intent.args["url"] == context["context_url"]


def test_context_follow_up_without_open_page_asks() -> None:
    intent = route("open this page", context_site="github")
    assert intent.name == "open_url"
    assert intent.args["url"] == "https://github.com"


def test_unknown_context_page_without_history_asks() -> None:
    intent = route("open this page")
    assert intent.name == "open_page"
    assert intent.args["page"] == "this"


# ---------------------------------------------------------------------------
# Dispatcher coverage
# ---------------------------------------------------------------------------
class FakeStore:
    def __init__(self) -> None:
        self.notes_data: list[dict] = []
        self.reminders: list[dict] = []

    def add_note(self, text: str) -> None:
        self.notes_data.append({"text": text, "created": 0})

    def notes(self, _limit: int = 20):
        return self.notes_data

    def clear_notes(self) -> None:
        self.notes_data = []

    def add_reminder(self, text: str, due: float, kind: str) -> None:
        self.reminders.append({"text": text, "due": due, "kind": kind})

    def list_reminders(self):
        return self.reminders

    def due_reminders(self):
        return []

    def cancel_reminders(self, kind=None, text_prefix=None):
        keep = []
        cancelled = 0
        for row in self.reminders:
            kind_ok = not kind or row["kind"] == kind
            prefix_ok = not text_prefix or row["text"].lower().startswith(text_prefix.lower())
            if kind_ok and prefix_ok:
                cancelled += 1
            else:
                keep.append(row)
        self.reminders = keep
        return cancelled


class FakeApps:
    def __init__(self) -> None:
        self.opened: list[str] = []
        self.browsers: list[tuple[str, str]] = []
        self.private: list[str] = []

    def resolve(self, name: str):
        return SimpleNamespace(kind="exe", target="x", display=name, score=1.0)

    def open(self, name: str):
        self.opened.append(name)
        return True, f"Opening {name}.", SimpleNamespace(display=name)

    def open_in_browser(self, url: str, browser: str) -> bool:
        self.browsers.append((url, browser))
        return True

    def open_private(self, browser: str = "chrome") -> bool:
        self.private.append(browser)
        return True

    def close(self, name: str):
        return True, f"Closed {name}."

    def focus(self, name: str) -> bool:
        return True


class FakeAnswers:
    class _LLM:
        available = False

    llm = _LLM()

    async def transform_text(self, _text: str, _prompt: str) -> str:
        return "transformed"


def _config(tmp_path: Path) -> Config:
    return Config(copy.deepcopy(DEFAULTS), tmp_path / "config.toml")


def test_every_action_intent_has_handler() -> None:
    intents = {
        "brightness_change",
        "brightness_down",
        "brightness_query",
        "brightness_set",
        "battery_status",
        "brightness_up",
        "cancel_shutdown",
        "clean",
        "clean_scan",
        "clipboard_clear",
        "clipboard_copy",
        "clipboard_fix",
        "clipboard_read",
        "clipboard_summarize",
        "close_app",
        "close_tab",
        "copy_file",
        "create_folder",
        "date",
        "empty_recycle",
        "find_file",
        "focus_app",
        "google",
        "health",
        "help",
        "ip_address",
        "latest_download",
        "lock",
        "logoff",
        "maximize_window",
        "media_next",
        "media_playpause",
        "media_prev",
        "media_stop",
        "mic_check",
        "minimize_window",
        "move_file",
        "music",
        "network_status",
        "new_tab",
        "note_add",
        "note_clear",
        "note_list",
        "open_app",
        "open_file",
        "open_page",
        "open_url",
        "private_window",
        "reminder_add",
        "reminder_list",
        "rename_file",
        "restart",
        "screenshot",
        "screen_off",
        "show_desktop",
        "shutdown",
        "sleep",
        "spotify",
        "switch_window",
        "task_view",
        "thanks",
        "time",
        "timer_set",
        "unsupported",
        "volume_change",
        "volume_down",
        "volume_mute",
        "volume_query",
        "volume_set",
        "volume_toggle",
        "volume_unmute",
        "volume_up",
        "weather",
        "youtube",
    }
    for name in intents:
        assert hasattr(ActionRunner, f"_do_{name}"), name


def _patch_system(monkeypatch) -> None:
    monkeypatch.setattr(actions_module.system, "set_volume", lambda level: True)
    monkeypatch.setattr(actions_module.system, "change_volume", lambda delta: 50)
    monkeypatch.setattr(actions_module.system, "get_volume", lambda: 42)
    monkeypatch.setattr(actions_module.system, "is_muted", lambda: False)
    monkeypatch.setattr(actions_module.system, "set_mute", lambda muted: True)
    monkeypatch.setattr(actions_module.system, "toggle_mute", lambda: True)
    monkeypatch.setattr(actions_module.system, "set_brightness", lambda level: True)
    monkeypatch.setattr(actions_module.system, "change_brightness", lambda delta: 55)
    monkeypatch.setattr(actions_module.system, "get_brightness", lambda: 60)
    monkeypatch.setattr(actions_module.system, "media", lambda action: None)
    monkeypatch.setattr(actions_module.system, "schedule_shutdown", lambda sec, rst: (True, "scheduled"))
    monkeypatch.setattr(actions_module.system, "cancel_shutdown", lambda: (True, "cancelled"))
    monkeypatch.setattr(actions_module.system, "sleep_pc", lambda hibernate=False: (True, "sleeping"))
    monkeypatch.setattr(actions_module.system, "turn_off_screen", lambda: None)
    monkeypatch.setattr(actions_module.system, "lock_pc", lambda: (True, "locked"))
    monkeypatch.setattr(actions_module.system, "logoff", lambda: (True, "signing out"))
    monkeypatch.setattr(actions_module.system, "recycle_bin_info", lambda: (2048, 2))
    monkeypatch.setattr(actions_module.system, "empty_recycle_bin", lambda: (True, "emptied"))
    monkeypatch.setattr(actions_module.system, "screenshot", lambda: (True, "saved", "x.png"))
    monkeypatch.setattr(actions_module.system, "show_desktop", lambda: None)
    monkeypatch.setattr(actions_module.system, "new_tab", lambda: None)
    monkeypatch.setattr(actions_module.system, "close_tab", lambda: None)
    monkeypatch.setattr(actions_module.system, "browser_shortcut", lambda action: None)
    monkeypatch.setattr(
        actions_module.system,
        "list_folder",
        lambda path, limit=30: (
            True,
            [
                {"name": "report.pdf", "path": path + r"\report.pdf", "dir": False, "size": 10},
                {"name": "Photos", "path": path + r"\Photos", "dir": True, "size": 0},
            ],
            2,
        ),
    )
    monkeypatch.setattr(actions_module.system, "clipboard_get", lambda: "hello")
    monkeypatch.setattr(actions_module.system, "clipboard_set", lambda text: True)
    monkeypatch.setattr(actions_module.system, "open_url", lambda url: True)
    monkeypatch.setattr(
        actions_module.system,
        "network_addresses",
        lambda: {"local": ["192.168.1.20"], "public": "203.0.113.7"},
    )
    monkeypatch.setattr(
        actions_module.system,
        "network_status",
        lambda: {
            "ssid": "HomeWiFi",
            "wifi_state": "connected",
            "adapters": ["Wi-Fi"],
            "internet": True,
        },
    )
    monkeypatch.setattr(
        actions_module.system,
        "battery",
        lambda: {"percent": 72, "plugged": False},
    )
    monkeypatch.setattr(
        actions_module.system,
        "recent_downloads",
        lambda limit=5: [
            {
                "path": r"C:\Users\test\Downloads\report.pdf",
                "name": "report.pdf",
                "mtime": 1.0,
                "size": 10,
            }
        ],
    )
    monkeypatch.setattr(actions_module.system, "open_path", lambda path: True)
    monkeypatch.setattr(actions_module.system, "minimize_window", lambda: None)
    monkeypatch.setattr(actions_module.system, "maximize_window", lambda: None)
    monkeypatch.setattr(actions_module.system, "switch_window", lambda reverse=False: None)
    monkeypatch.setattr(actions_module.system, "task_view", lambda: None)
    monkeypatch.setattr(actions_module.system, "google_search", lambda query: None)
    monkeypatch.setattr(actions_module.system, "youtube_search", lambda query: None)
    monkeypatch.setattr(actions_module.system, "spotify_search", lambda query: None)
    monkeypatch.setattr(actions_module.system, "find_files", lambda query, limit=20: [r"C:\tmp\budget.xlsx"])
    monkeypatch.setattr(actions_module.webbrowser, "open", lambda url: True)

    report = SimpleNamespace(total_size=1024, total_files=2)
    monkeypatch.setattr(actions_module, "scan", lambda age: report)
    monkeypatch.setattr(actions_module, "clean", lambda age: report)
    monkeypatch.setattr(actions_module, "report_markdown", lambda r, cleaned=False: "report")

    monkeypatch.setattr(actions_module.diagnostics, "snapshot", lambda: {"ok": True})
    monkeypatch.setattr(actions_module.diagnostics, "report_markdown", lambda data: "health")
    monkeypatch.setattr(actions_module.diagnostics, "spoken_summary", lambda data: "health")
    monkeypatch.setattr(actions_module, "get_weather", lambda city: _fake_weather())

    monkeypatch.setattr(
        actions_module.appfinder,
        "find_app",
        lambda name, limit=10: [
            {
                "name": "Stremio",
                "path": r"C:\Users\test\AppData\Local\Programs\Stremio",
                "kind": "installed",
                "uninstall": r'"C:\Users\test\AppData\Local\Programs\Stremio\unins000.exe"',
                "version": "5.0.28",
                "publisher": "Stremio",
                "score": 1.0,
                "source": "registry",
            }
        ],
    )
    monkeypatch.setattr(
        actions_module.appfinder,
        "find_uninstaller",
        lambda name: {
            "name": "Stremio",
            "path": r"C:\Users\test\AppData\Local\Programs\Stremio",
            "uninstall": r'"C:\Users\test\AppData\Local\Programs\Stremio\unins000.exe"',
            "version": "5.0.28",
            "location": r"C:\Users\test\AppData\Local\Programs\Stremio",
        }
        if "strem" in name.lower()
        else None,
    )
    monkeypatch.setattr(
        actions_module.appfinder,
        "launch_uninstaller",
        lambda app: (True, f"Launched `{app['uninstall']}` for {app['name']}."),
    )

    audio = pytest.importorskip("jimmy.services.audio")
    monkeypatch.setattr(audio, "ensure_input_ready", lambda: {"available": True, "name": "Mic", "level": 0.5})


def _fake_weather():
    class Weather:
        def markdown(self):
            return "sunny"

        def spoken(self):
            return "sunny"

    return Weather()


def _execute(monkeypatch, tmp_path: Path, name: str, args: dict, confirmed: bool = False):
    _patch_system(monkeypatch)
    runner = ActionRunner(_config(tmp_path), FakeStore(), FakeApps(), FakeAnswers())
    return asyncio.run(runner.execute(Intent(name=name, args=args, raw=name), confirmed=confirmed))


@pytest.mark.parametrize(
    "name,args,confirmed",
    [
        ("help", {}, False),
        ("thanks", {}, False),
        ("time", {}, False),
        ("date", {}, False),
        ("weather", {}, False),
        ("health", {}, False),
        ("mic_check", {}, False),
        ("volume_set", {"level": 30}, False),
        ("volume_up", {}, False),
        ("volume_down", {}, False),
        ("volume_change", {"delta": -20}, False),
        ("volume_toggle", {}, False),
        ("volume_mute", {}, False),
        ("volume_unmute", {}, False),
        ("volume_query", {}, False),
        ("brightness_set", {"level": 30}, False),
        ("brightness_up", {}, False),
        ("brightness_down", {}, False),
        ("brightness_change", {"delta": 20}, False),
        ("brightness_query", {}, False),
        ("media_playpause", {}, False),
        ("media_next", {}, False),
        ("media_prev", {}, False),
        ("media_stop", {}, False),
        ("music", {}, False),
        ("shutdown", {}, True),
        ("restart", {}, True),
        ("cancel_shutdown", {}, False),
        ("sleep", {}, False),
        ("sleep", {"hibernate": True}, False),
        ("screen_off", {}, False),
        ("lock", {}, False),
        ("logoff", {}, True),
        ("empty_recycle", {}, True),
        ("clean_scan", {}, False),
        ("clean", {}, True),
        ("screenshot", {}, False),
        ("show_desktop", {}, False),
        ("new_tab", {}, False),
        ("close_tab", {}, False),
        ("browser_shortcut", {"action": "back"}, False),
        ("list_folder", {"folder": "downloads"}, False),
        ("find_app", {"name": "stremio"}, False),
        ("uninstall_app", {"name": "stremio"}, False),
        ("uninstall_app", {"name": "stremio"}, True),
        ("search_internet", {}, False),
        ("timer_cancel", {"kind": "timer"}, False),
        ("private_window", {"browser": "chrome"}, False),
        ("clipboard_read", {}, False),
        ("clipboard_copy", {"text": "hello"}, False),
        ("clipboard_clear", {}, False),
        ("clipboard_summarize", {}, False),
        ("clipboard_fix", {}, False),
        ("note_add", {"text": "buy milk"}, False),
        ("note_list", {}, False),
        ("note_clear", {}, False),
        ("reminder_add", {"text": "to call mom at 6 pm"}, False),
        ("reminder_add", {"text": "alarm at 7 am"}, False),
        ("reminder_list", {}, False),
        ("timer_set", {"seconds": 300}, False),
        ("open_app", {"name": "notepad"}, False),
        ("close_app", {"name": "notepad"}, False),
        ("focus_app", {"name": "notepad"}, False),
        ("open_url", {"url": "https://example.com", "browser": "chrome"}, False),
        ("open_url", {"url": "https://example.com"}, False),
        ("open_page", {"page": "login"}, False),
        ("google", {"query": "cats"}, False),
        ("google", {"query": "cats", "browser": "chrome"}, False),
        ("youtube", {"query": "lofi"}, False),
        ("spotify", {"query": "lofi"}, False),
        ("find_file", {"query": "budget"}, False),
        ("ip_address", {}, False),
        ("battery_status", {}, False),
        ("network_status", {}, False),
        ("latest_download", {"action": "open"}, False),
        ("latest_download", {"action": "list"}, False),
        ("minimize_window", {}, False),
        ("maximize_window", {}, False),
        ("switch_window", {"reverse": False}, False),
        ("task_view", {}, False),
        ("unsupported", {"kind": "delete"}, False),
        ("unsupported", {"kind": "message"}, False),
        ("unsupported", {"kind": "calendar"}, False),
        ("unsupported", {"kind": "photo"}, False),
        ("unsupported", {"kind": "order"}, False),
        ("unsupported", {"kind": "wifi_password"}, False),
        ("unsupported", {"kind": "page_summary"}, False),
        ("unsupported", {"kind": "print"}, False),
        ("unsupported", {"kind": "scan"}, False),
        ("unsupported", {"kind": "record"}, False),
        ("unsupported", {"kind": "temperature"}, False),
        ("unsupported", {"kind": "close_window"}, False),
    ],
)
def test_action_handlers_run(monkeypatch, tmp_path: Path, name: str, args: dict, confirmed: bool) -> None:
    result = _execute(monkeypatch, tmp_path, name, args, confirmed)
    assert isinstance(result, ActionResult)
    assert result.markdown or result.speech or result.silent


def test_ip_address_reports_the_patched_values(monkeypatch, tmp_path: Path) -> None:
    result = _execute(monkeypatch, tmp_path, "ip_address", {})
    assert "203.0.113.7" in result.markdown
    assert "192.168.1.20" in result.markdown


def test_open_app_missing_desktop_app_falls_back_to_web(monkeypatch, tmp_path: Path) -> None:
    _patch_system(monkeypatch)
    opened: list[str] = []
    apps = FakeApps()
    apps.open = lambda name: (False, "missing", SimpleNamespace(display=name))
    monkeypatch.setattr(actions_module.system, "open_url", lambda url: opened.append(url) or True)

    runner = ActionRunner(_config(tmp_path), FakeStore(), apps, FakeAnswers())
    result = asyncio.run(runner.execute(Intent(name="open_app", args={"name": "spotify"})))

    assert opened == ["https://open.spotify.com"]
    assert "browser" in result.markdown.lower()


def test_open_page_without_context_is_helpful(monkeypatch, tmp_path: Path) -> None:
    result = _execute(monkeypatch, tmp_path, "open_page", {"page": "this"})
    assert "don't have a page open" in result.markdown.lower()


# ---------------------------------------------------------------------------
# Regressions for the four observed real-world failures
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected,expected_args",
    [
        ("can you search the internet?", "search_internet", {}),
        ("delete them", "delete_tracked", {}),
        ("find stremio application in my pc", "find_app", {"name": "stremio"}),
        ("where is stremio installed", "find_app", {"name": "stremio"}),
        ("uninstall stremio", "uninstall_app", {"name": "stremio"}),
        ("unistall stremio", "uninstall_app", {"name": "stremio"}),
        ("can you find stremio application in my fc", "find_app", {"name": "stremio"}),
        ("find stremio on my pc", "find_app", {"name": "stremio"}),
        ("you do that for me", "do_last", {}),
        ("cancel my timer", "timer_cancel", {"kind": "timer"}),
        ("stop my alarm", "timer_cancel", {"kind": "alarm"}),
        ("5 squared", "math", {"expression": "5 **2"}),
        ("open my email", "open_app", {"name": "email"}),
        ("what's in my downloads folder", "list_folder", {"folder": "downloads"}),
        ("play", "media_playpause", {}),
        ("take a photo", "unsupported", {"kind": "photo"}),
        ("order pizza", "unsupported", {"kind": "order"}),
        ("go back", "browser_shortcut", {"action": "back"}),
        ("zoom in", "browser_shortcut", {"action": "zoom_in"}),
    ],
)
def test_observed_failure_routes(text: str, expected: str, expected_args: dict) -> None:
    intent = route(text)
    assert intent.name == expected
    for key, value in expected_args.items():
        assert intent.args[key] == value


def test_delete_after_scan_uses_the_real_cleaner(monkeypatch, tmp_path: Path) -> None:
    _patch_system(monkeypatch)
    runner = ActionRunner(_config(tmp_path), FakeStore(), FakeApps(), FakeAnswers())
    runner.last_scan = SimpleNamespace(total_size=1024, total_files=2)

    result = asyncio.run(
        runner.execute(Intent(name="delete_tracked", args={}, raw="delete them"), confirmed=True)
    )

    assert "2 files deleted" in result.metric
    assert runner.last_scan is None


def test_delete_without_scan_does_not_pretend(monkeypatch, tmp_path: Path) -> None:
    result = _execute(monkeypatch, tmp_path, "delete_tracked", {}, confirmed=True)
    assert result.confirm is False
    assert "scan my pc" in result.markdown.lower()


def test_do_last_launches_the_real_uninstaller(monkeypatch, tmp_path: Path) -> None:
    _patch_system(monkeypatch)
    runner = ActionRunner(_config(tmp_path), FakeStore(), FakeApps(), FakeAnswers())
    runner.last_found_app = {"name": "Stremio"}

    pending = asyncio.run(
        runner.execute(Intent(name="do_last", args={}, raw="you do that for me"))
    )
    assert pending.confirm is True
    assert "Stremio" in pending.markdown

    done = asyncio.run(
        runner.execute(Intent(name="do_last", args={}, raw="you do that for me"), confirmed=True)
    )
    assert "Launched" in done.markdown
    assert "unins000.exe" in done.metric


def test_find_file_falls_back_to_installed_apps(monkeypatch, tmp_path: Path) -> None:
    _patch_system(monkeypatch)
    monkeypatch.setattr(actions_module.system, "find_files", lambda query, limit=20: [])
    runner = ActionRunner(_config(tmp_path), FakeStore(), FakeApps(), FakeAnswers())

    result = asyncio.run(
        runner.execute(Intent(name="find_file", args={"query": "stremio"}, raw="find stremio"))
    )

    assert "installed matches" in result.markdown.lower()
    assert "Stremio" in result.markdown
    assert runner.last_found_app is not None


def test_find_app_never_invents_a_missing_app(monkeypatch, tmp_path: Path) -> None:
    _patch_system(monkeypatch)
    monkeypatch.setattr(actions_module.appfinder, "find_app", lambda name, limit=10: [])
    runner = ActionRunner(_config(tmp_path), FakeStore(), FakeApps(), FakeAnswers())

    result = asyncio.run(
        runner.execute(Intent(name="find_app", args={"name": "streamlabs"}, raw="find streamlabs"))
    )

    assert "no installed app" in result.markdown.lower()
    assert runner.last_found_app is None


def test_search_internet_returns_real_results(monkeypatch, tmp_path: Path) -> None:
    _patch_system(monkeypatch)

    class FakeSearch:
        async def search(self, query: str):
            return SimpleNamespace(
                instant="",
                results=[
                    SimpleNamespace(
                        title="Python",
                        url="https://python.org",
                        snippet="The Python language",
                        content="",
                    )
                ],
            )

    runner = ActionRunner(
        _config(tmp_path), FakeStore(), FakeApps(), FakeAnswers(), FakeSearch()
    )
    result = asyncio.run(
        runner.execute(
            Intent(name="search_internet", args={"query": "python"}, raw="search python")
        )
    )

    assert "python.org" in result.markdown
    assert result.metric == "1 web results"
    assert result.sources[0]["url"] == "https://python.org"
