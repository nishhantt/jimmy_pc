"""Hotkey strings must convert to pynput grammar and Win32 virtual keys."""
from __future__ import annotations

from jimmy.services.hotkeys import _to_native, _to_pynput


def test_default_hotkey_is_converted() -> None:
    assert _to_pynput("ctrl+alt+j") == "<ctrl>+<alt>+j"


def test_spaces_and_aliases_are_normalised() -> None:
    assert _to_pynput("Control + Shift + Escape") == "<ctrl>+<shift>+<esc>"
    assert _to_pynput("win+space") == "<cmd>+<space>"
    assert _to_pynput("alt+pgdn") == "<alt>+<page_down>"


def test_pynput_accepts_the_converted_combo() -> None:
    from pynput import keyboard

    for combo in ("ctrl+alt+j", "win+shift+s", "ctrl+f4", "alt+space"):
        keyboard.HotKey.parse(_to_pynput(combo))


def test_native_combo_for_default_hotkey() -> None:
    modifiers, key = _to_native("ctrl+j")
    assert modifiers & 0x0002  # MOD_CONTROL
    assert modifiers & 0x4000  # MOD_NOREPEAT
    assert key == 0x4A


def test_native_combo_parses_aliases_and_function_keys() -> None:
    modifiers, key = _to_native("Control + Alt + F4")
    assert modifiers & 0x0002 and modifiers & 0x0001
    assert key == 0x73  # VK_F4

    modifiers, key = _to_native("win+space")
    assert modifiers & 0x0008 and key == 0x20


def test_native_combo_rejects_unknown_keys() -> None:
    assert _to_native("ctrl+definitely_not_a_key") is None
