"""Deterministic local file actions: open, create, copy, move, rename.

These are real filesystem checks in a temp directory, so a handler that merely
claims success fails the suite.
"""
from __future__ import annotations

import asyncio
import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

import jimmy.core.actions as actions_module
from jimmy.config import DEFAULTS, Config
from jimmy.core.actions import ActionRunner
from jimmy.core.models import Intent


class _Store:
    def add_note(self, text: str) -> None:
        pass

    def notes(self, limit: int = 20):
        return []

    def clear_notes(self) -> None:
        pass

    def add_reminder(self, text: str, due: float, kind: str = "reminder") -> int:
        return 1

    def list_reminders(self):
        return []


class _Apps:
    def resolve(self, name: str):
        return SimpleNamespace(kind="unknown", display=name, target="")

    def open(self, name: str):
        return True, f"Opening {name}.", SimpleNamespace(display=name)

    def open_in_browser(self, url: str, browser: str) -> bool:
        return True

    def open_private(self, browser: str = "chrome") -> bool:
        return True

    def close(self, name: str):
        return True, f"Closed {name}."

    def focus(self, name: str) -> bool:
        return True


class _Answers:
    class _LLM:
        available = False

    llm = _LLM()

    async def transform_text(self, text: str, prompt: str) -> str:
        return "summary"


def _runner(tmp_path: Path) -> ActionRunner:
    config = Config(copy.deepcopy(DEFAULTS), tmp_path / "config.toml")
    return ActionRunner(config, _Store(), _Apps(), _Answers())


def _run(runner: ActionRunner, name: str, args: dict, confirmed: bool = False):
    return asyncio.run(
        runner.execute(Intent(name=name, args=args, raw=name), confirmed=confirmed)
    )


@pytest.fixture(autouse=True)
def _quiet_system(monkeypatch):
    monkeypatch.setattr(actions_module.system, "reveal_in_explorer", lambda path: True)
    monkeypatch.setattr(actions_module.system, "find_files", lambda query, limit=20: [])


def test_copy_file_copies_real_file(tmp_path: Path) -> None:
    source = tmp_path / "budget.xlsx"
    source.write_text("hello", encoding="utf-8")
    destination = tmp_path / "inbox"
    destination.mkdir()

    result = _run(
        _runner(tmp_path),
        "copy_file",
        {"source": str(source), "destination": str(destination)},
    )

    copied = destination / "budget.xlsx"
    assert copied.is_file()
    assert copied.read_text(encoding="utf-8") == "hello"
    assert str(copied) in result.markdown


def test_copy_file_refuses_to_overwrite(tmp_path: Path) -> None:
    source = tmp_path / "budget.xlsx"
    source.write_text("new", encoding="utf-8")
    destination = tmp_path / "inbox"
    destination.mkdir()
    (destination / "budget.xlsx").write_text("old", encoding="utf-8")

    result = _run(
        _runner(tmp_path),
        "copy_file",
        {"source": str(source), "destination": str(destination)},
    )

    assert "won't overwrite" in result.markdown.lower()
    assert (destination / "budget.xlsx").read_text(encoding="utf-8") == "old"


def test_move_file_needs_confirmation_then_moves(tmp_path: Path) -> None:
    source = tmp_path / "report.pdf"
    source.write_text("pdf", encoding="utf-8")
    destination = tmp_path / "docs"
    destination.mkdir()
    runner = _runner(tmp_path)

    pending = _run(
        runner, "move_file", {"source": str(source), "destination": str(destination)}
    )
    assert pending.confirm is True
    assert source.is_file()

    done = _run(
        runner,
        "move_file",
        {"source": str(source), "destination": str(destination)},
        confirmed=True,
    )
    assert not source.exists()
    assert (destination / "report.pdf").is_file()
    assert str(destination / "report.pdf") in done.markdown


def test_rename_file_needs_confirmation_then_renames(tmp_path: Path) -> None:
    source = tmp_path / "budget.xlsx"
    source.write_text("data", encoding="utf-8")
    runner = _runner(tmp_path)

    pending = _run(
        runner, "rename_file", {"source": str(source), "new_name": "report.xlsx"}
    )
    assert pending.confirm is True
    assert source.is_file()

    _run(
        runner,
        "rename_file",
        {"source": str(source), "new_name": "report.xlsx"},
        confirmed=True,
    )
    assert not source.exists()
    assert (tmp_path / "report.xlsx").is_file()


def test_rename_file_rejects_path_separator(tmp_path: Path) -> None:
    source = tmp_path / "budget.xlsx"
    source.write_text("data", encoding="utf-8")

    result = _run(
        _runner(tmp_path),
        "rename_file",
        {"source": str(source), "new_name": "sub/report.xlsx"},
        confirmed=True,
    )

    assert "without folders" in result.markdown.lower()
    assert source.is_file()


def test_create_folder_creates_real_folder(tmp_path: Path) -> None:
    result = _run(
        _runner(tmp_path), "create_folder", {"name": "notes", "location": str(tmp_path)}
    )

    assert (tmp_path / "notes").is_dir()
    assert str(tmp_path / "notes") in result.markdown


def test_create_folder_rejects_unknown_location(tmp_path: Path) -> None:
    result = _run(
        _runner(tmp_path),
        "create_folder",
        {"name": "notes", "location": "definitely-not-a-folder-xyz"},
    )

    assert "couldn't find a folder" in result.markdown.lower()
    assert not (tmp_path / "notes").exists()


def test_open_file_uses_windows_default_handler(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "notes.txt"
    target.write_text("hello", encoding="utf-8")
    opened: list[str] = []
    monkeypatch.setattr(
        actions_module.system, "open_path", lambda path: opened.append(path) or True
    )

    result = _run(_runner(tmp_path), "open_file", {"query": str(target)})

    assert opened == [str(target)]
    assert "Opening" in result.markdown


def test_open_file_reports_missing_file_honestly(tmp_path: Path) -> None:
    result = _run(
        _runner(tmp_path), "open_file", {"query": "definitely-missing-file.docx"}
    )

    assert "couldn't find" in result.markdown.lower()
