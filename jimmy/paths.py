"""Filesystem locations used by Jimmy."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Jimmy"


def project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _local_appdata() -> Path:
    raw = os.environ.get("LOCALAPPDATA")
    if raw:
        return Path(raw)
    return Path.home() / "AppData" / "Local"


def data_dir() -> Path:
    raw = os.environ.get("JIMMY_DATA")
    return Path(raw) if raw else _local_appdata() / APP_NAME


def models_dir() -> Path:
    return data_dir() / "models"


def cache_dir() -> Path:
    return data_dir() / "cache"


def logs_dir() -> Path:
    return data_dir() / "logs"


def db_path() -> Path:
    return data_dir() / "jimmy.db"


def pictures_dir() -> Path:
    return Path.home() / "Pictures" / APP_NAME


def config_path() -> Path:
    """Prefer a config beside the project; fall back to AppData if read-only."""
    raw = os.environ.get("JIMMY_CONFIG")
    if raw:
        return Path(raw)

    candidate = project_root() / "config.toml"
    try:
        candidate.parent.mkdir(parents=True, exist_ok=True)
        return candidate
    except OSError:
        return data_dir() / "config.toml"


def ensure_dirs() -> None:
    for folder in (data_dir(), models_dir(), cache_dir(), logs_dir(), pictures_dir()):
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
