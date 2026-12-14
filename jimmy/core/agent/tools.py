"""File-system tool registry for the Jimmy agent.

Every tool has a name, a description for the planner, the argument names it
accepts, and whether it is destructive. Destructive tools never run without
explicit confirmation (enforced by the executor, see executor.py).

Deletion is intentionally NOT offered: Jimmy can move things to a holding
folder, but permanent deletion stays a manual action.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: tuple[str, ...]
    destructive: bool
    run: Callable[..., str]


@dataclass
class ToolResult:
    ok: bool
    message: str
    data: dict = field(default_factory=dict)


def _desktop() -> Path:
    return Path.home() / "Desktop"


def _downloads() -> Path:
    return Path.home() / "Downloads"


def resolve_location(text: str) -> Path:
    """Map friendly names ('desktop', 'downloads') to real folders; otherwise a path."""
    key = (text or "").strip().lower()
    known = {
        "desktop": _desktop(),
        "my desktop": _desktop(),
        "downloads": _downloads(),
        "my downloads": _downloads(),
        "documents": Path.home() / "Documents",
        "my documents": Path.home() / "Documents",
    }
    if key in known:
        return known[key]
    return Path(os.path.expandvars(os.path.expanduser(text))).resolve()


def create_folder(path: str) -> ToolResult:
    target = resolve_location(path)
    if target.exists():
        return ToolResult(True, f"The folder already exists: {target}", {"path": str(target)})
    target.mkdir(parents=True)
    return ToolResult(True, f"Created folder {target}", {"path": str(target)})


def find_files(folder: str, pattern: str, limit: int = 20) -> ToolResult:
    root = resolve_location(folder)
    if not root.is_dir():
        return ToolResult(False, f"{root} is not a folder I can read.")
    needle = pattern.lower().strip()
    hits: list[str] = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if needle in name.lower():
                hits.append(os.path.join(dirpath, name))
                if len(hits) >= limit:
                    break
        if len(hits) >= limit:
            break
    if not hits:
        return ToolResult(True, f"No files matching '{pattern}' in {root}.", {"matches": []})
    return ToolResult(True, f"Found {len(hits)} match(es).", {"matches": hits})


def largest_files(folder: str, count: int = 10) -> ToolResult:
    root = resolve_location(folder)
    if not root.is_dir():
        return ToolResult(False, f"{root} is not a folder I can read.")
    sized: list[tuple[int, str]] = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            full = os.path.join(dirpath, name)
            try:
                sized.append((os.path.getsize(full), full))
            except OSError:
                continue
    sized.sort(reverse=True)
    top = [{"path": p, "bytes": s} for s, p in sized[: max(1, int(count))]]
    return ToolResult(True, f"Measured {len(sized)} files in {root}.", {"largest": top})


def move_path(source: str, destination: str) -> ToolResult:
    src = resolve_location(source)
    dst = resolve_location(destination)
    if not src.exists():
        return ToolResult(False, f"{src} does not exist.")
    if dst.exists():
        return ToolResult(False, f"{dst} already exists; refusing to overwrite.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return ToolResult(True, f"Moved {src.name} to {dst.parent}.", {"path": str(dst)})


def copy_path(source: str, destination: str) -> ToolResult:
    src = resolve_location(source)
    dst = resolve_location(destination)
    if not src.exists():
        return ToolResult(False, f"{src} does not exist.")
    if dst.exists():
        return ToolResult(False, f"{dst} already exists; refusing to overwrite.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)
    return ToolResult(True, f"Copied {src.name} to {dst}.", {"path": str(dst)})


def rename_path(path: str, new_name: str) -> ToolResult:
    src = resolve_location(path)
    if not src.exists():
        return ToolResult(False, f"{src} does not exist.")
    if Path(new_name).name != new_name:
        return ToolResult(False, "The new name must not contain folder separators.")
    dst = src.with_name(new_name)
    if dst.exists():
        return ToolResult(False, f"{dst.name} already exists; refusing to overwrite.")
    src.rename(dst)
    return ToolResult(True, f"Renamed to {dst.name}.", {"path": str(dst)})


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool("create_folder", "Create a folder (parents included). Safe, non-destructive.",
             ("path",), False, create_folder),
        Tool("find_files", "Find files whose name contains a pattern under a folder.",
             ("folder", "pattern", "limit"), False, find_files),
        Tool("largest_files", "List the largest files under a folder, biggest first.",
             ("folder", "count"), False, largest_files),
        Tool("move_path", "Move a file or folder. Refuses to overwrite existing targets.",
             ("source", "destination"), True, move_path),
        Tool("copy_path", "Copy a file or folder. Refuses to overwrite existing targets.",
             ("source", "destination"), True, copy_path),
        Tool("rename_path", "Rename a file or folder in place. Refuses to overwrite.",
             ("path", "new_name"), True, rename_path),
    ]
}


def describe_registry() -> str:
    """Compact tool list for the planner prompt."""
    lines = []
    for t in TOOLS.values():
        flag = " (needs confirmation)" if t.destructive else ""
        lines.append(f"- {t.name}({', '.join(t.args)}): {t.description}{flag}")
    return "\n".join(lines)
