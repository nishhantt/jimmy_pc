from __future__ import annotations

import pytest

from jimmy.core.router import normalize, route


@pytest.mark.parametrize(
    "text,expected",
    [
        ("open chrome", "open_app"),
        ("Open the Chrome app please.", "open_app"),
        ("hey jimmy open notepad", "open_app"),
        ("chrome open", "open_app"),
        ("i want to launch spotify", "open_app"),
        ("open youtube", "open_app"),
        ("open github.com", "open_url"),
        ("switch to word", "focus_app"),
        ("close spotify", "close_app"),
        ("shut down the pc", "shutdown"),
        ("can you please shut down my computer?", "shutdown"),
        ("turn off the laptop", "shutdown"),
        ("restart", "restart"),
        ("reboot the computer", "restart"),
        ("lock the screen", "lock"),
        ("set volume to sixty", "volume_set"),
        ("volume 40", "volume_set"),
        ("turn the volume up", "volume_up"),
        ("make it louder", "volume_up"),
        ("dim the screen", "brightness_down"),
        ("set brightness to 70", "brightness_set"),
        ("next song", "media_next"),
        ("previous track", "media_prev"),
        ("play some music", "music"),
        ("play lo-fi beats on youtube", "youtube"),
        ("search youtube for python tutorial", "youtube"),
        ("google best laptops 2026", "google"),
        ("open chrome and search for flights to delhi", "google"),
        ("open youtube in chrome", "open_url"),
        ("open login page in github", "open_url"),
        ("open the login page in github", "open_url"),
        ("open github login page", "open_url"),
        ("in github open the login page", "open_url"),
        ("open the login page", "open_page"),
        ("open settings in chrome", "open_url"),
        ("search for python decorators", "web_search"),
        ("what's the time", "time"),
        ("what is the time", "time"),
        ("What is the time?", "time"),
        ("what is the current time now", "time"),
        ("what day is it today", "date"),
        ("what is the date", "date"),
        ("what is today's date", "date"),
        ("what is the volume", "volume_query"),
        ("what is my volume", "volume_query"),
        ("what is the brightness", "brightness_query"),
        ("what is my screen brightness", "brightness_query"),
        ("check my microphone", "mic_check"),
        ("is my microphone working", "mic_check"),
        ("my mic is not working", "mic_check"),
        ("test the mic", "mic_check"),
        ("thanks", "thanks"),
        ("never mind", "stop"),
        ("what can you do", "help"),
        ("empty the recycle bin", "empty_recycle"),
        ("clean my pc", "clean"),
        ("make my laptop faster", "game_mode"),
        ("scan my pc for junk", "clean_scan"),
        ("take a screenshot", "screenshot"),
        ("what's on my clipboard", "clipboard_read"),
        ("copy hello world to clipboard", "clipboard_copy"),
        ("show my notes", "note_list"),
        ("note buy milk", "note_add"),
        ("remember my locker code is 1234", "note_add"),
        ("show my reminders", "reminder_list"),
        ("remind me to call mom at 6 pm", "reminder_add"),
        ("set a timer for 5 minutes", "timer_set"),
        ("find the file budget", "find_file"),
        ("where is my report file", "find_file"),
        ("weather in delhi", "weather"),
        ("what's the weather", "weather"),
        ("play despacito on spotify", "spotify"),
        ("what is my battery percentage", "battery_status"),
        ("how much ram do i have", "pc_specs"),
        ("is my pc slow", "health"),
        ("what is the capital of france", "ask"),
        ("how to make pasta", "ask"),
    ],
)
def test_routes(text: str, expected: str) -> None:
    assert route(text).name == expected, text


def test_normalize_removes_wake_word_and_politeness() -> None:
    assert normalize("Hey Jimmy, could you please open Chrome?") == "open chrome"


def test_question_with_known_command_is_not_sent_to_web() -> None:
    intent = route("what's my battery level")
    assert intent.name == "battery_status"
    assert intent.kind == "action"


def test_unknown_question_is_a_query() -> None:
    intent = route("why is the sky blue")
    assert intent.kind == "query"


def test_shutdown_requires_control_kind() -> None:
    assert route("shutdown").kind == "control"


def test_qt_milliseconds_are_not_timers() -> None:
    # A sentence with no timer keyword should not become a timer.
    assert route("we should meet sometime").name == "chat"


def test_open_site_in_browser() -> None:
    intent = route("open youtube in chrome")
    assert intent.name == "open_url"
    assert intent.args["browser"] == "chrome"
    assert intent.args["url"] == "https://www.youtube.com"


def test_open_site_page() -> None:
    intent = route("open login page in github")
    assert intent.name == "open_url"
    assert intent.args["url"] == "https://github.com/login"
    assert intent.args["site"] == "github"
    assert intent.args["page"] == "login"


def test_follow_up_page_uses_last_site() -> None:
    intent = route("in this open the login page", context_site="github")
    assert intent.name == "open_url"
    assert intent.args["url"] == "https://github.com/login"


def test_page_without_site_asks_which_site() -> None:
    intent = route("open the login page")
    assert intent.name == "open_page"
    assert intent.args["page"] == "login"


def test_youtube_in_youtube_is_still_a_search() -> None:
    intent = route("open lofi in youtube")
    assert intent.name == "youtube"
    assert intent.args["query"] == "lofi"
