"""Logging setup."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from . import paths


def setup(debug: bool = False) -> None:
    paths.ensure_dirs()
    level = logging.DEBUG if debug else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)

    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S"
    )

    file_handler = RotatingFileHandler(
        paths.logs_dir() / "jimmy.log",
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(fmt)
    root.addHandler(console)

    for noisy in (
        "httpx",
        "httpcore",
        "urllib3",
        "huggingface_hub",
        "faster_whisper",
        "trafilatura",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)
