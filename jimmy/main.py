"""Application entry point."""
from __future__ import annotations

import asyncio
import ctypes
import logging
import subprocess
import sys

import qasync
from PySide6.QtWidgets import QApplication

from . import logsetup, paths
from .app import Assistant
from .config import Config
from .ui import theme
from .ui.window import JimmyWindow

log = logging.getLogger(__name__)

_MUTEX = None


def _claim_instance() -> bool:
    global _MUTEX
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _MUTEX = kernel32.CreateMutexW(None, False, "JimmyAssistantMutex_v1")
        return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def _already_running() -> None:
    try:
        ctypes.windll.user32.MessageBoxW(
            0,
            "Jimmy is already running in the background.\n\n"
            "Press Ctrl + J to open the chat.\n\n"
            "(Clicking the icon or the tray dot does not open it - that is by design.)",
            "Jimmy",
            0x40,
        )
    except Exception:
        print("Jimmy is already running.")


def relaunch() -> None:
    """Drop the single-instance mutex and start a fresh detached process."""
    global _MUTEX
    if _MUTEX:
        try:
            ctypes.windll.kernel32.CloseHandle(int(_MUTEX))
        except Exception:
            pass
        _MUTEX = None
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    subprocess.Popen(
        [sys.executable, "-m", "jimmy"],
        cwd=str(paths.project_root()),
        creationflags=flags,
    )
    log.info("Relaunched Jimmy")


def main(argv: list[str] | None = None) -> int:
    argv = list(argv or sys.argv)
    logsetup.setup(debug="--debug" in argv)
    paths.ensure_dirs()

    if not _claim_instance():
        _already_running()
        return 0

    config = Config.load()

    app = QApplication(argv)
    app.setApplicationName("Jimmy")
    app.setApplicationDisplayName("Jimmy")
    app.setOrganizationName("Jimmy")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(JimmyWindow._make_icon())
    theme.tune_fonts()
    app.setStyleSheet(theme.QSS)

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    assistant = Assistant(config, app)

    with loop:
        try:
            loop.run_until_complete(assistant.run())
        except KeyboardInterrupt:
            log.info("Interrupted")
            loop.run_until_complete(assistant.shutdown())
        except Exception:
            log.exception("Fatal error")
            try:
                loop.run_until_complete(assistant.shutdown())
            except Exception:
                log.exception("Shutdown failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
