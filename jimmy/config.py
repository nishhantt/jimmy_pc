"""TOML configuration with safe defaults."""
from __future__ import annotations

import copy
import logging
import os
from pathlib import Path
from typing import Any

import tomllib
import tomli_w

from . import paths

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "assistant": {
        "name": "Jimmy",
        "user_name": "",
        "hotkey": "ctrl+j",
        "restart_hotkey": "ctrl+alt+j",
        "wake_word": False,
        "beep": True,
        "confirm_destructive": True,
        "start_hidden": True,
        "subtitle_language": "english",
    },
    "stt": {
        "model": "base.en",
        "device": "auto",
        "compute_type": "int8",
        "language": "en",
        "cpu_threads": 0,
        "input_device": "",
        "beam_size": 1,
    },
    "tts": {
        "engine": "auto",
        "voice": "en-GB-RyanNeural",
        "rate": "+6%",
        "volume": "+0%",
        "speak_answers": True,
        "speak_confirmations": True,
        "max_speech_chars": 420,
    },
    "llm": {
        "provider": "auto",
        "model": "huihui_ai/llama3.2-abliterate:3b",
        "base_url": "",
        "api_key_env": "OPENAI_API_KEY",
        "temperature": 0.3,
        "max_tokens": 600,
        "timeout": 60,
    },
    "search": {
        "max_results": 5,
        "fetch_pages": 3,
        "timeout": 8,
        "region": "us-en",
        "cache_minutes": 10,
    },
    "ui": {
        "always_on_top": True,
        "position": "bottom-right",
        "opacity": 0.98,
    },
    "safety": {
        "allow_shutdown": True,
        "clean_min_age_minutes": 10,
    },
}

VOICES = [
    ("Ryan — British male (default)", "en-GB-RyanNeural"),
    ("Sonia — British female", "en-GB-SoniaNeural"),
    ("Andrew — American male", "en-US-AndrewNeural"),
    ("Aria — American female", "en-US-AriaNeural"),
    ("Guy — American male", "en-US-GuyNeural"),
    ("Jenny — American female", "en-US-JennyNeural"),
    ("Prabhat — Indian male", "en-IN-PrabhatNeural"),
    ("Neerja — Indian female", "en-IN-NeerjaNeural"),
]

STT_MODELS = ["base.en", "small.en", "medium.en", "distil-small.en", "tiny.en"]


def _deep_merge(base: dict, incoming: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _load_dotenv() -> None:
    """Read a simple KEY=VALUE .env from the project root (no dependency)."""
    candidate = paths.project_root() / ".env"
    if not candidate.exists():
        return
    try:
        lines = candidate.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


class Config:
    def __init__(self, data: dict[str, Any], path: Path):
        self.data = data
        self.path = path

    # ------------------------------------------------------------------
    @classmethod
    def load(cls) -> "Config":
        _load_dotenv()
        path = paths.config_path()
        data: dict[str, Any] = {}
        if path.exists():
            try:
                with path.open("rb") as handle:
                    data = tomllib.load(handle)
            except Exception as exc:  # pragma: no cover - defensive
                log.error("Could not read %s: %s", path, exc)
        merged = _deep_merge(DEFAULTS, data)
        if not merged["llm"].get("base_url") and os.environ.get("JIMMY_LLM_BASE"):
            merged["llm"]["base_url"] = os.environ["JIMMY_LLM_BASE"]
        cfg = cls(merged, path)
        if not path.exists():
            cfg.save()
        return cfg

    # ------------------------------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("wb") as handle:
                tomli_w.dump(self.data, handle)
        except Exception as exc:  # pragma: no cover - defensive
            log.error("Could not save config: %s", exc)

    # ------------------------------------------------------------------
    def api_key(self) -> str:
        import os

        env_name = self.get("llm.api_key_env", "") or ""
        if env_name:
            value = os.environ.get(env_name, "")
            if value:
                return value
        for name in (
            "GROQ_API_KEY",
            "OPENAI_API_KEY",
            "OPENROUTER_API_KEY",
            "TOGETHER_API_KEY",
            "DEEPSEEK_API_KEY",
            "XAI_API_KEY",
        ):
            if os.environ.get(name):
                return os.environ[name]
        return ""
