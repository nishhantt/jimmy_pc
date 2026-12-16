"""Startup-app control and RAM-heavy process cleanup via chat commands."""
from __future__ import annotations

import asyncio
import copy
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import jimmy.core.actions as actions_module
from jimmy.config import DEFAULTS, Config
from jimmy.core.actions import ActionRunner
from jimmy.core.router import route


@pytest.mark.parametrize(
    "text,name,args",
    [
        ("list startup apps", "startup_list", {}),
        ("show my startup apps", "startup_list", {}),
        ("disable spotify at startup", "startup_toggle", {"name": "spotify", "enabled": False}),
        ("enable startup for discord", "startup_toggle", {"name": "discord", "enabled": True}),
        ("turn off onedrive from startup", "startup_toggle", {"name": "onedrive", "enabled": False}),
        ("end heavy apps", "end_heavy_apps", {}),
        ("close apps eating ram", "end_heavy_apps", {}),
        ("open task manager", "open_app", {"name": "task manager"}),
        ("open startup apps", "open_app", {"name": "startup apps"}),
    ],
)
def test_task_manager_routes(text: str, name: str, args: dict) -> None:
    intent = route(text)
    assert intent.name == name, (text, intent)
    for key, value in args.items():
        assert intent.args.get(key) == value, (text, intent.args)


class FakeApps:
    def __init__(self) -> None:
        self.closed: list[str] = []

    def close(self, name: str) -> tuple[bool, str]:
        self.closed.append(name)
        return True, f"Closed {name}."


def test_startup_toggle_and_heavy_app_cleanup(monkeypatch, tmp_path: Path) -> None:
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        actions_module.system,
        "startup_apps",
        lambda: [{"name": "Spotify", "command": "spotify.exe", "enabled": True}],
    )
    monkeypatch.setattr(
        actions_module.system,
        "set_startup_app",
        lambda name, enabled: calls.append((name, enabled)) or (True, "done"),
    )
    monkeypatch.setattr(
        actions_module,
        "heavy_processes",
        lambda limit=5: [
            {"name": "chrome.exe", "memory": 12.5, "count": 7},
            {"name": "System", "memory": 4.0, "count": 1},
        ],
    )
    config = Config(copy.deepcopy(DEFAULTS), tmp_path / "config.toml")
    runner = ActionRunner(config, None, FakeApps(), None)

    asyncio.run(runner.execute(route("disable spotify at startup")))
    assert calls == [("Spotify", False)]

    intent = route("end heavy apps")
    pending = asyncio.run(runner.execute(intent))
    assert pending.confirm
    assert intent.args["names"] == ["chrome.exe"]

    done = asyncio.run(runner.execute(intent, confirmed=True))
    assert runner.apps.closed == ["chrome.exe"]
    assert "chrome.exe" in done.markdown
