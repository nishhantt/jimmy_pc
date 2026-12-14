"""Safe disk cleanup for the places that actually fill up on Windows."""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

from .models import CleanReport, CleanTargetReport
from .system import is_admin, recycle_bin_info

log = logging.getLogger(__name__)


def format_bytes(size: float) -> str:
    size = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{size:.2f} TB"


@dataclass
class CleanTarget:
    key: str
    label: str
    path: Path
    patterns: tuple[str, ...] = ("*",)
    recursive: bool = True
    needs_admin: bool = False
    browser: str = ""
    min_age_minutes: int = 10


def _browser_cache_targets() -> list[CleanTarget]:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    targets: list[CleanTarget] = []
    chromium = {
        "chrome": ("Chrome", local / "Google/Chrome/User Data", "chrome.exe"),
        "edge": ("Edge", local / "Microsoft/Edge/User Data", "msedge.exe"),
        "brave": ("Brave", local / "BraveSoftware/Brave-Browser/User Data", "brave.exe"),
    }
    for key, (label, root, process) in chromium.items():
        if not root.exists():
            continue
        try:
            profiles = [p for p in root.iterdir() if p.is_dir() and (p.name == "Default" or p.name.startswith("Profile"))]
        except OSError:
            continue
        for profile in profiles:
            for cache_name in ("Cache", "Code Cache", "GPUCache", "DawnCache", "ShaderCache"):
                cache_path = profile / cache_name
                if cache_path.exists():
                    targets.append(
                        CleanTarget(
                            key=f"{key}_{profile.name}_{cache_name.replace(' ', '_').lower()}",
                            label=f"{label} cache ({profile.name})",
                            path=cache_path,
                            browser=process,
                        )
                    )

    firefox_root = local / "Mozilla/Firefox/Profiles"
    if firefox_root.exists():
        try:
            profiles = [p for p in firefox_root.iterdir() if p.is_dir()]
        except OSError:
            profiles = []
        for profile in profiles:
            cache = profile / "cache2"
            if cache.exists():
                targets.append(
                    CleanTarget(
                        key=f"firefox_{profile.name}",
                        label=f"Firefox cache ({profile.name[:16]})",
                        path=cache,
                        browser="firefox.exe",
                    )
                )
    return targets


def _targets(min_age_minutes: int = 10) -> list[CleanTarget]:
    temp = Path(os.environ.get("TEMP", "")) if os.environ.get("TEMP") else None
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    programdata = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))

    targets: list[CleanTarget] = []
    if temp and temp.exists():
        targets.append(CleanTarget("user_temp", "Your temporary files", temp, min_age_minutes=min_age_minutes))
    windows_temp = Path(r"C:\Windows\Temp")
    if windows_temp.exists():
        targets.append(
            CleanTarget(
                "windows_temp",
                "Windows temporary files",
                windows_temp,
                min_age_minutes=min_age_minutes,
            )
        )
    crash = local / "CrashDumps"
    if crash.exists():
        targets.append(CleanTarget("crash_dumps", "App crash dumps", crash, min_age_minutes=min_age_minutes))

    wer = programdata / "Microsoft/Windows/WER"
    for sub in ("ReportArchive", "ReportQueue"):
        folder = wer / sub
        if folder.exists():
            targets.append(
                CleanTarget(
                    f"wer_{sub.lower()}",
                    "Windows error reports",
                    folder,
                    needs_admin=True,
                    min_age_minutes=min_age_minutes,
                )
            )

    explorer = local / "Microsoft/Windows/Explorer"
    if explorer.exists():
        targets.append(
            CleanTarget(
                "thumbnails",
                "Thumbnail cache",
                explorer,
                patterns=("thumbcache_*.db", "iconcache_*.db"),
                recursive=False,
                min_age_minutes=min_age_minutes,
            )
        )

    targets.extend(_browser_cache_targets())

    delivery = Path(r"C:\Windows/SoftwareDistribution/DeliveryOptimization")
    if delivery.exists():
        targets.append(
            CleanTarget(
                "delivery_optimization",
                "Windows update download cache",
                delivery,
                needs_admin=True,
                min_age_minutes=min_age_minutes,
            )
        )
    return targets


def is_safe_path(path: Path, allowed_roots: list[Path] | None = None) -> bool:
    """True only for a path strictly inside one of the cleanup roots."""
    roots = allowed_roots or [t.path for t in _targets(0)]
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            real_root = root.resolve()
        except OSError:
            continue
        if resolved == real_root:
            return False
        try:
            if resolved.is_relative_to(real_root):
                return True
        except (ValueError, OSError):
            continue
    return False


def _browser_running(process_name: str) -> bool:
    if not process_name:
        return False
    for proc in psutil.process_iter(["name"]):
        try:
            if (proc.info.get("name") or "").lower() == process_name.lower():
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def _walk_files(target: CleanTarget, min_age_seconds: int):
    if not target.path.exists():
        return
    stack = [target.path]
    depth = 0
    seen = 0
    while stack and depth < 10:
        current = stack.pop()
        depth = len(current.parts) - len(target.path.parts)
        if depth > 9:
            continue
        try:
            entries = list(os.scandir(current))
        except (OSError, PermissionError):
            continue
        for entry in entries:
            seen += 1
            if seen > 200_000:
                return
            try:
                if entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction()):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if target.recursive:
                        stack.append(Path(entry.path))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                if not _matches(entry.name, target.patterns):
                    continue
                if min_age_seconds > 0:
                    age = time.time() - entry.stat(follow_symlinks=False).st_mtime
                    if age < min_age_seconds:
                        continue
                yield Path(entry.path)
            except (OSError, ValueError):
                continue


def _matches(name: str, patterns: tuple[str, ...]) -> bool:
    if patterns == ("*",):
        return True
    from fnmatch import fnmatch

    return any(fnmatch(name.lower(), pattern.lower()) for pattern in patterns)


def _real_key(path: Path) -> str:
    try:
        return os.path.realpath(str(path)).casefold()
    except OSError:
        return str(path).casefold()


def scan(min_age_minutes: int = 10) -> CleanReport:
    admin = is_admin()
    report = CleanReport()
    groups: dict[str, CleanTargetReport] = {}
    order: list[str] = []
    seen_paths: set[str] = set()

    for target in _targets(min_age_minutes):
        path_key = _real_key(target.path)
        if path_key in seen_paths:
            continue
        seen_paths.add(path_key)
        label_key = target.label.strip().casefold()
        entry = groups.get(label_key)
        if entry is None:
            entry = CleanTargetReport(
                key=target.key, label=target.label, path=str(target.path)
            )
            groups[label_key] = entry
            order.append(label_key)

        if target.needs_admin and not admin:
            if entry.files == 0:
                entry.skipped = "needs administrator"
            continue
        if target.browser and _browser_running(target.browser):
            if entry.files == 0:
                entry.skipped = "browser is running"
            continue
        try:
            for file_path in _walk_files(target, min_age_minutes * 60):
                try:
                    entry.size += file_path.stat().st_size
                    entry.files += 1
                except OSError:
                    entry.errors += 1
        except Exception as exc:
            log.debug("scan failed for %s: %s", target.label, exc)
            entry.errors += 1

    report.targets = [groups[key] for key in order]
    size, _ = recycle_bin_info()
    report.recycle_size = size
    return report


def clean(min_age_minutes: int = 10) -> CleanReport:
    """Delete only files inside the whitelisted cleanup roots."""
    admin = is_admin()
    report = CleanReport()
    roots = [t.path for t in _targets(min_age_minutes)]
    groups: dict[str, CleanTargetReport] = {}
    order: list[str] = []
    seen_paths: set[str] = set()

    for target in _targets(min_age_minutes):
        path_key = _real_key(target.path)
        if path_key in seen_paths:
            continue
        seen_paths.add(path_key)
        label_key = target.label.strip().casefold()
        entry = groups.get(label_key)
        if entry is None:
            entry = CleanTargetReport(
                key=target.key, label=target.label, path=str(target.path)
            )
            groups[label_key] = entry
            order.append(label_key)

        if target.needs_admin and not admin:
            if entry.files == 0:
                entry.skipped = "needs administrator"
            continue
        if target.browser and _browser_running(target.browser):
            if entry.files == 0:
                entry.skipped = "browser is running"
            continue

        removed_dirs: list[Path] = []
        for file_path in list(_walk_files(target, min_age_minutes * 60)):
            if not is_safe_path(file_path, roots):
                log.warning("Refusing to delete outside cleanup roots: %s", file_path)
                continue
            try:
                size = file_path.stat().st_size
                os.remove(file_path)
                entry.size += size
                entry.files += 1
                removed_dirs.append(file_path.parent)
            except (OSError, PermissionError):
                entry.errors += 1

        # tidy up empty directories, never the target root itself
        if target.recursive:
            for folder in sorted(set(removed_dirs), key=lambda p: len(p.parts), reverse=True):
                current = folder
                while current != target.path and is_safe_path(current, roots):
                    try:
                        if any(current.iterdir()):
                            break
                        current.rmdir()
                    except OSError:
                        break
                    current = current.parent

    report.targets = [groups[key] for key in order]

    if report.total_size > 0:
        ok, _ = _empty_recycle_quiet()
        if ok:
            report.recycle_size = 0
    return report


def _empty_recycle_quiet() -> tuple[bool, str]:
    from .system import empty_recycle_bin

    return empty_recycle_bin()


def report_markdown(report: CleanReport, cleaned: bool = False) -> str:
    lines = []
    total = report.total_size
    if cleaned:
        lines.append(f"**Cleaned {format_bytes(total)}** across {sum(t.files for t in report.targets)} files.")
    else:
        lines.append(f"I found **{format_bytes(total)}** I can safely clean.")
    lines.append("")
    for target in report.targets:
        if target.files == 0 and target.size == 0:
            continue
        suffix = f" — {target.skipped}" if target.skipped else ""
        lines.append(f"- {target.label}: **{format_bytes(target.size)}** ({target.files} files){suffix}")
    if report.recycle_size:
        lines.append(f"- Recycle bin: **{format_bytes(report.recycle_size)}**")
    skipped: dict[str, list[str]] = {}
    for target in report.targets:
        if target.skipped and target.files == 0 and target.size == 0:
            skipped.setdefault(target.skipped, []).append(target.label)
    if skipped:
        parts = []
        for reason, labels in skipped.items():
            if len(labels) == 1:
                parts.append(f"{labels[0]} ({reason})")
            else:
                parts.append(f"{len(labels)} targets ({reason})")
        lines.append(f"*Skipped: {'; '.join(parts)}.*")
    if total == 0:
        lines.append("Nothing worth deleting right now — your PC is already tidy.")
    return "\n".join(lines)
