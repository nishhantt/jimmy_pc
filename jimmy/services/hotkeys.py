"""Global hotkey bridge (native Windows hotkey -> Qt signal).

``RegisterHotKey`` is the primary mechanism because it keeps working when the
focused window is elevated (low-level keyboard hooks are blocked by UIPI in that
case).  pynput remains as a fallback for unusual key combinations.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import re
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

from ..config import Config

log = logging.getLogger(__name__)


_MODIFIERS = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "option": "alt",
    "shift": "shift",
    "win": "cmd",
    "super": "cmd",
    "meta": "cmd",
    "cmd": "cmd",
}

_ALIASES = {
    "esc": "esc",
    "escape": "esc",
    "return": "enter",
    "del": "delete",
    "ins": "insert",
    "pgup": "page_up",
    "pgdn": "page_down",
    "spacebar": "space",
    "capslock": "caps_lock",
    "numlock": "num_lock",
    "scrolllock": "scroll_lock",
    "printscreen": "print_screen",
}

_MOD_BITS = {
    "ctrl": 0x0002,   # MOD_CONTROL
    "alt": 0x0001,    # MOD_ALT
    "shift": 0x0004,  # MOD_SHIFT
    "cmd": 0x0008,    # MOD_WIN
}
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312
_HOTKEY_ID = 0xB001
_RESTART_ID = 0xB002


def _tokens(hotkey: str) -> list[str]:
    value = (hotkey or "ctrl+j").strip().lower().replace(" ", "")
    cleaned: list[str] = []
    for token in value.split("+"):
        if not token:
            continue
        if token.startswith("<") and token.endswith(">"):
            token = token[1:-1]
        cleaned.append(token)
    return cleaned


def _to_pynput(hotkey: str) -> str:
    """Convert ``ctrl+j`` into pynput's ``<ctrl>+j`` grammar."""
    parts: list[str] = []
    for token in _tokens(hotkey):
        name = _MODIFIERS.get(token) or _ALIASES.get(token)
        if name is None:
            name = token if re.fullmatch(r"f\d{1,2}", token) else None
        if name is not None:
            parts.append(f"<{name}>")
        elif len(token) == 1:
            parts.append(token)
        else:
            parts.append(f"<{token}>")
    return "+".join(parts)


# Virtual-key codes for names that are not single characters.
_VK_NAMES = {
    "space": 0x20, "esc": 0x1B, "escape": 0x1B, "enter": 0x0D, "return": 0x0D,
    "tab": 0x09, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "ins": 0x2D, "home": 0x24, "end": 0x23,
    "page_up": 0x21, "page_down": 0x22, "pgup": 0x21, "pgdn": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "print_screen": 0x2C, "printscreen": 0x2C, "pause": 0x13,
}


def _to_native(hotkey: str) -> tuple[int, int] | None:
    """Return ``(modifiers, virtual_key)`` for the Win32 API, or None."""
    modifiers = 0
    key: int | None = None
    for token in _tokens(hotkey):
        canonical = _MODIFIERS.get(token) or _ALIASES.get(token) or token
        if canonical in _MOD_BITS:
            modifiers |= _MOD_BITS[canonical]
            continue
        if len(token) == 1 and (token.isalnum() or token in "`-=[]\\;',./"):
            key = ord(token.upper())
            continue
        if re.fullmatch(r"f\d{1,2}", token):
            number = int(token[1:])
            if 1 <= number <= 24:
                key = 0x6F + number  # VK_F1 = 0x70
                continue
        if canonical in _VK_NAMES:
            key = _VK_NAMES[canonical]
            continue
        return None
    if key is None:
        return None
    return modifiers | _MOD_NOREPEAT, key


class _NativeHotkeyFilter(QAbstractNativeEventFilter):
    """Turns WM_HOTKEY thread messages into plain callbacks."""

    def __init__(self, callbacks: dict[int, Callable[[], None]]) -> None:
        super().__init__()
        self._callbacks = callbacks

    def nativeEventFilter(self, event_type, message):  # noqa: N802 - Qt API
        try:
            if bytes(event_type) not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                return False, 0
            msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
            if msg.message == _WM_HOTKEY:
                callback = self._callbacks.get(int(msg.wParam))
                if callback is not None:
                    callback()
        except Exception:  # noqa: BLE001 - never break the Qt event loop
            return False, 0
        return False, 0


class HotkeyBridge(QObject):
    triggered = Signal()
    restart_requested = Signal()

    def __init__(self, config: Config) -> None:
        super().__init__()
        self._display_hotkey = (config.get("assistant.hotkey", "ctrl+j") or "ctrl+j")
        restart = (
            config.get("assistant.restart_hotkey", "ctrl+alt+j") or "ctrl+alt+j"
        )
        self._restart_display = restart
        self._hotkey = _to_pynput(self._display_hotkey)
        self._restart_hotkey = _to_pynput(restart)
        self._native_combo = _to_native(self._display_hotkey)
        self._restart_native = _to_native(restart)
        self._listener = None
        self._native_filter: _NativeHotkeyFilter | None = None
        self._registered: set[int] = set()

    @property
    def hotkey(self) -> str:
        return self._hotkey

    @property
    def display_hotkey(self) -> str:
        return self._display_hotkey.replace("+", " + ").upper()

    # ------------------------------------------------------------------
    def _fire(self) -> None:
        self.triggered.emit()

    def _fire_restart(self) -> None:
        self.restart_requested.emit()

    def _start_native(self) -> bool:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return False
        try:
            user32 = ctypes.windll.user32
        except Exception:  # noqa: BLE001 - not Windows
            return False
        combos = (
            (_HOTKEY_ID, self._native_combo, self.display_hotkey, self._fire),
            (
                _RESTART_ID,
                self._restart_native,
                self._restart_display.replace("+", " + ").upper(),
                self._fire_restart,
            ),
        )
        callbacks: dict[int, Callable[[], None]] = {}
        for hotkey_id, combo, label, callback in combos:
            if combo is None:
                continue
            modifiers, key = combo
            if user32.RegisterHotKey(None, hotkey_id, modifiers, key):
                self._registered.add(hotkey_id)
                callbacks[hotkey_id] = callback
            else:
                log.warning(
                    "Could not reserve %s natively (it may be owned by another app)",
                    label,
                )
        if not callbacks:
            return False
        self._native_filter = _NativeHotkeyFilter(callbacks)
        app.installNativeEventFilter(self._native_filter)
        log.info(
            "Hotkeys ready (native): %s, %s",
            self.display_hotkey,
            self._restart_display.replace("+", " + ").upper(),
        )
        return True

    def _stop_native(self) -> None:
        if self._registered:
            try:
                for hotkey_id in self._registered:
                    ctypes.windll.user32.UnregisterHotKey(None, hotkey_id)
            except Exception:  # noqa: BLE001
                pass
            self._registered.clear()
        if self._native_filter is not None:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is not None:
                try:
                    app.removeNativeEventFilter(self._native_filter)
                except Exception:  # noqa: BLE001
                    pass
            self._native_filter = None

    def start(self) -> bool:
        if self._start_native():
            return True
        try:
            from pynput import keyboard

            mapping = {
                self._hotkey: self._fire,
                self._restart_hotkey: self._fire_restart,
            }
            self._listener = keyboard.GlobalHotKeys(mapping)
            self._listener.daemon = True
            self._listener.start()
            log.info(
                "Hotkeys ready (pynput fallback): %s, %s",
                self.display_hotkey,
                self._restart_display.replace("+", " + ").upper(),
            )
            return True
        except Exception as exc:
            log.warning("Could not register hotkey %s: %s", self.display_hotkey, exc)
            self._listener = None
            return False

    def stop(self) -> None:
        self._stop_native()
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None
