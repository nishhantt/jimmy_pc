"""Real Windows app discovery and uninstall helpers.

Nothing here guesses.  Apps come from the Windows uninstall registry or from
actual directories/executables on disk.  Uninstallers are the exact command
strings Windows itself would run.
"""
from __future__ import annotations

import logging
import os
import re
import shlex
import shutil
import subprocess
from difflib import SequenceMatcher
from pathlib import Path

log = logging.getLogger(__name__)

_SKIP_DIRS = {
    "cache",
    "caches",
    "logs",
    "temp",
    "tmp",
    "updates",
    "update",
    "installer",
    "installers",
    "resources",
    "locales",
    "node_modules",
    "__pycache__",
    ".git",
}

_UNINSTALL_RE = re.compile(r"(?:^|[\\/])(?:unins\d*|uninstall|uninstaller|uninst|setup)[^\\/]*\.exe$", re.I)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def app_score(query: str, candidate: str) -> float:
    left, right = _norm(query), _norm(candidate)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    # Substring credit only for meaningful names.  Without the length guard,
    # "streamlabs" matches every one-letter folder like "S".
    if len(left) >= 4 and len(right) >= 4 and (left in right or right in left):
        return 0.92
    left_tokens, right_tokens = set(left.split()), set(right.split())
    if (
        left_tokens
        and min(len(token) for token in left_tokens) >= 2
        and left_tokens <= right_tokens
    ):
        return 0.88
    return SequenceMatcher(None, left, right).ratio()


def _path_key(path: str) -> str:
    if not path:
        return ""
    try:
        return os.path.realpath(path).rstrip("\\/").casefold()
    except OSError:
        return path.rstrip("\\/").casefold()


def registry_apps() -> list[dict]:
    """Every installed app Windows knows about, read from the real registry."""
    try:
        import winreg
    except Exception as exc:  # pragma: no cover - non-Windows test hosts
        log.debug("registry unavailable: %s", exc)
        return []

    roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    subkeys = (
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
        r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    )
    views = (winreg.KEY_READ, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    apps: list[dict] = []
    seen: set[tuple[str, str]] = set()

    for root in roots:
        for subkey in subkeys:
            for view in views:
                try:
                    key = winreg.OpenKey(root, subkey, 0, view)
                except OSError:
                    continue
                index = 0
                while True:
                    try:
                        child_name = winreg.EnumKey(key, index)
                        index += 1
                    except OSError:
                        break
                    try:
                        child = winreg.OpenKey(key, child_name)
                        name = str(winreg.QueryValueEx(child, "DisplayName")[0] or "").strip()
                        if not name:
                            continue
                        try:
                            uninstall = str(winreg.QueryValueEx(child, "UninstallString")[0] or "").strip()
                        except OSError:
                            uninstall = ""
                        try:
                            location = str(winreg.QueryValueEx(child, "InstallLocation")[0] or "").strip()
                        except OSError:
                            location = ""
                        try:
                            version = str(winreg.QueryValueEx(child, "DisplayVersion")[0] or "").strip()
                        except OSError:
                            version = ""
                        try:
                            publisher = str(winreg.QueryValueEx(child, "Publisher")[0] or "").strip()
                        except OSError:
                            publisher = ""
                    except OSError:
                        continue

                    fingerprint = (name.casefold(), uninstall.casefold())
                    if fingerprint in seen:
                        continue
                    seen.add(fingerprint)
                    apps.append(
                        {
                            "name": name,
                            "uninstall": uninstall,
                            "location": location,
                            "version": version,
                            "publisher": publisher,
                            "source": "registry",
                        }
                    )
    return apps


def _search_roots() -> list[Path]:
    roots = []
    for env in ("LOCALAPPDATA", "APPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA"):
        value = os.environ.get(env)
        if value:
            roots.append(Path(value))
    for candidate in (
        Path.home() / "AppData/Local/Programs",
        Path.home() / "AppData/Roaming",
        Path.home() / "AppData/Local",
        Path(r"C:\Program Files"),
        Path(r"C:\Program Files (x86)"),
    ):
        roots.append(candidate)

    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        try:
            key = os.path.realpath(str(root)).casefold()
        except OSError:
            key = str(root).casefold()
        if key in seen or not root.is_dir():
            continue
        seen.add(key)
        unique.append(root)
    return unique


def find_app(name: str, limit: int = 10) -> list[dict]:
    """Find installed apps/directories/executables matching ``name``."""
    query = (name or "").strip()
    if not query:
        return []

    results: list[dict] = []
    seen_paths: set[str] = set()

    for app in registry_apps():
        score = app_score(query, app["name"])
        if score < 0.72:
            continue
        path = app.get("location") or ""
        if not path and app.get("uninstall"):
            path = app["uninstall"].split('"')[1] if '"' in app["uninstall"] else app["uninstall"]
        key = _path_key(path) or app["name"].casefold()
        if key in seen_paths:
            continue
        seen_paths.add(key)
        results.append(
            {
                "name": app["name"],
                "path": path,
                "kind": "installed",
                "uninstall": app.get("uninstall", ""),
                "version": app.get("version", ""),
                "publisher": app.get("publisher", ""),
                "score": score,
                "source": "registry",
            }
        )

    visited = 0
    for root in _search_roots():
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack and visited < 12_000:
            folder, depth = stack.pop()
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for entry in entries:
                visited += 1
                if visited >= 12_000:
                    break
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.casefold() in _SKIP_DIRS or entry.name.startswith("."):
                            continue
                        score = app_score(query, entry.name)
                        if score >= 0.86:
                            key = _path_key(entry.path)
                            if key not in seen_paths:
                                seen_paths.add(key)
                                results.append(
                                    {
                                        "name": entry.name,
                                        "path": entry.path,
                                        "kind": "folder",
                                        "score": score,
                                        "source": "filesystem",
                                    }
                                )
                        if depth < 3:
                            stack.append((Path(entry.path), depth + 1))
                    elif entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".exe"):
                        score = app_score(query, Path(entry.name).stem)
                        if score >= 0.9:
                            key = _path_key(entry.path)
                            if key not in seen_paths:
                                seen_paths.add(key)
                                results.append(
                                    {
                                        "name": Path(entry.name).stem,
                                        "path": entry.path,
                                        "kind": "exe",
                                        "score": score,
                                        "source": "filesystem",
                                    }
                                )
                except OSError:
                    continue

    def rank(item: dict) -> tuple:
        registry_first = 0 if item.get("source") == "registry" and item["score"] >= 0.86 else 1
        return (registry_first, -item["score"], str(item.get("path") or "").casefold())

    results.sort(key=rank)
    return results[: max(1, limit)]


def find_uninstaller(name: str) -> dict | None:
    """Return the best real uninstall command for an installed app."""
    query = (name or "").strip()
    if not query:
        return None

    best: dict | None = None
    best_score = 0.0
    for app in registry_apps():
        score = app_score(query, app["name"])
        if score >= 0.72 and score > best_score and app.get("uninstall"):
            best = app
            best_score = score
    if best:
        return best

    # No registry entry: look for a real uninstall*.exe inside a matching folder.
    for match in find_app(query, limit=8):
        folder = Path(match["path"])
        if folder.is_file():
            folder = folder.parent
        if not folder.is_dir():
            continue
        try:
            for candidate in folder.rglob("*.exe"):
                if _UNINSTALL_RE.search(str(candidate)):
                    return {
                        "name": match["name"],
                        "uninstall": f'"{candidate}"',
                        "location": str(folder),
                        "version": "",
                        "publisher": "",
                        "source": "filesystem",
                    }
        except OSError:
            continue
    return None


def split_command(command: str) -> list[str]:
    command = (command or "").strip()
    if not command:
        return []
    if command.startswith('"'):
        end = command.find('"', 1)
        if end > 0:
            exe = command[1:end]
            rest = command[end + 1 :].strip()
            return [exe] + (shlex.split(rest, posix=False) if rest else [])
    parts = shlex.split(command, posix=False)
    if parts:
        parts[0] = parts[0].strip('"')
    return parts


def launch_uninstaller(app: dict) -> tuple[bool, str]:
    """Launch the exact uninstaller. Success means it started, not finished."""
    command = (app.get("uninstall") or "").strip()
    if not command:
        return (False, "No uninstall command was registered for that app.")
    parts = split_command(command)
    if not parts:
        return (False, "The registered uninstall command is empty.")
    try:
        subprocess.Popen(parts, close_fds=True)
    except OSError as exc:
        # Fall back to Windows shell so quoted paths and MSI entries still work.
        try:
            subprocess.Popen(command, shell=True, close_fds=True)
        except OSError as shell_exc:
            log.warning("uninstaller failed: %s / %s", exc, shell_exc)
            return (False, f"I couldn't start the uninstaller: {shell_exc}")
    return (True, f'Launched `{parts[0]}` for {app.get("name") or "the app"}.')


def winget_uninstall(name: str) -> tuple[bool, str]:
    """Last-resort uninstall through winget, with the real exit output."""
    winget = shutil.which("winget")
    if not winget:
        return (False, "winget is not available on this PC.")
    try:
        result = subprocess.run(
            [
                winget,
                "uninstall",
                "--name",
                name,
                "--exact",
                "--silent",
                "--accept-source-agreements",
                "--disable-interactivity",
            ],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return (False, f"winget failed: {exc}")
    output = (result.stdout or result.stderr or "").strip()
    return (result.returncode == 0, output[-800:] or f"winget exited with {result.returncode}.")
