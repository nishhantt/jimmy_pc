"""Live grounding for every model prompt.

The context card is rebuilt for each request, so the clock is never stale and
the model always sees the real profile and the true tool surface.  The hardware
values are the fixed profile of this laptop; live values are fetched by the
system-query tool when the user asks for a fresh reading.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

USER_NAME = "Nishant"
CPU = "Intel Core i7"
RAM = "16GB"
GPU = "Intel Iris Xe"

CAPABILITIES = (
    "open/close/focus apps; switch, minimize or maximize windows; show desktop; task view; "
    "open websites; Google, YouTube and Spotify; web search only when explicitly asked; "
    "volume, brightness and media keys; screenshots; screen off; lock, sleep, restart or "
    "shut down with confirmation; battery, network, IP, health, weather, time, date and math; "
    "scan and clean whitelisted temp/cache folders; empty the recycle bin; find installed "
    "apps and uninstall with confirmation; find, list, open, copy, move, rename or create "
    "folders/files; notes, reminders, timers and clipboard; download and retime subtitles; "
    "self-training from validated examples; read-only PowerShell inspection plus guided "
    "PowerShell commands, with destructive commands confirmed and one self-correction retry."
)

UNAVAILABLE = (
    "phone calls, SMS/WhatsApp/Telegram/email, smart-home or external hardware control, "
    "printing, booking or ordering, reading the page already open in your browser, and "
    "reading saved Wi-Fi passwords"
)


def hardware_profile() -> dict[str, str]:
    home = str(Path.home())
    return {
        "User": USER_NAME,
        "OS": "Windows",
        "CPU": CPU,
        "RAM": RAM,
        "GPU": GPU,
        "Home Dir": home,
    }


def build_context_card() -> str:
    """The card injected into every system prompt, built at call time."""
    now = datetime.now().strftime("%A, %B %d, %Y at %I:%M %p")
    profile = hardware_profile()
    lines = [
        "[LIVE GROUNDING — use this, never guess]",
        f"Clock: {now}",
        "Profile: " + " | ".join(f"{key}: {value}" for key, value in profile.items()),
        f"Real tools: {CAPABILITIES}",
        f"Not available: {UNAVAILABLE}.",
        "Common sense: resolve pronouns and follow-ups from the recent conversation; "
        "check real state with a tool instead of guessing hardware, files, dates or results.",
        "Style: 1-3 direct, practical sentences. No preamble, no fluff, no unsolicited links "
        "or web searches, and no refusal of a legitimate local PC task.",
    ]
    return "\n".join(lines)


def ground_system(prompt: str) -> str:
    """Append a freshly built context card to a system prompt."""
    return f"{prompt.rstrip()}\n\n{build_context_card()}"
