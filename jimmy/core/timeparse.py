"""Natural-language time parsing for reminders and timers."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

_UNIT_SECONDS = {
    "s": 1,
    "sec": 1,
    "secs": 1,
    "second": 1,
    "seconds": 1,
    "m": 60,
    "min": 60,
    "mins": 60,
    "minute": 60,
    "minutes": 60,
    "h": 3600,
    "hr": 3600,
    "hrs": 3600,
    "hour": 3600,
    "hours": 3600,
    "d": 86400,
    "day": 86400,
    "days": 86400,
}

_DURATION_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|sec|s|minutes?|mins?|min|m|hours?|hrs?|hr|h|days?|d)\b",
    re.IGNORECASE,
)

_WORD_NUMBERS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "forty five": 45,
    "sixty": 60,
    "ninety": 90,
}


def parse_duration(text: str) -> int | None:
    """Return seconds from phrases like '1 hour 30 minutes' or '90 seconds'."""
    lowered = text.lower().strip()

    if re.search(r"\bhalf an hour\b", lowered):
        return 30 * 60
    if re.search(r"\ban hour and a half\b|\b1\.5 hours\b", lowered):
        return 90 * 60

    total = 0.0
    for match in _DURATION_RE.finditer(lowered):
        amount = float(match.group(1))
        unit = match.group(2).lower().rstrip(".")
        total += amount * _UNIT_SECONDS.get(unit, 60)

    if total > 0:
        return int(total)

    # "in ten minutes", "for twenty mins"
    word_match = re.search(
        r"\b(a|an|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty|sixty|ninety)\s+"
        r"(seconds?|minutes?|mins?|hours?|hrs?)\b",
        lowered,
    )
    if word_match:
        amount = _WORD_NUMBERS.get(word_match.group(1), 1)
        unit = word_match.group(2)
        seconds = 60 if unit.startswith("min") else 3600 if unit.startswith("h") else 1
        return int(amount * seconds)

    if re.fullmatch(r"\s*\d+\s*", lowered):
        return int(lowered.strip()) * 60
    return None


def parse_reminder(text: str, now: datetime | None = None) -> tuple[str, datetime | None]:
    """Split 'call mom at 6pm' into ('call mom', datetime)."""
    now = now or datetime.now()
    original = text.strip()
    cleaned = re.sub(r"^\s*(?:to|that)\s+", "", original, flags=re.IGNORECASE)

    # 1) Relative durations: "in 10 minutes", "after 2 hours"
    relative = re.search(r"\b(?:in|after)\s+(.+)$", cleaned, flags=re.IGNORECASE)
    if relative:
        tail = relative.group(1)
        seconds = parse_duration(tail)
        if seconds:
            before = cleaned[: relative.start()].strip(" ,.")
            duration = _DURATION_RE.search(tail)
            after = tail[duration.end() :].strip(" ,.") if duration else ""
            after = re.sub(r"^(?:to|and)\s+", "", after, flags=re.IGNORECASE)
            spoken = before or after or "Reminder"
            spoken = re.sub(r"\s+(?:at|by|on)$", "", spoken, flags=re.IGNORECASE)
            return (spoken, now + timedelta(seconds=seconds))

    # 2) Calendar expressions, e.g. "tomorrow at 9", "on friday at 5pm"
    try:
        import dateparser.search

        found = dateparser.search.search_dates(
            cleaned,
            languages=["en"],
            settings={
                "PREFER_DATES_FROM": "future",
                "RELATIVE_BASE": now,
                "DATE_ORDER": "DMY",
                "RETURN_AS_TIMEZONE_AWARE": False,
            },
        )
    except Exception:
        found = None

    if found:
        phrase, due = found[-1]
        spoken = cleaned.replace(phrase, " ").strip(" ,.")
        spoken = re.sub(r"\s+(?:at|by|on|to)$", "", spoken, flags=re.IGNORECASE)
        spoken = re.sub(r"^(?:at|by|on|to)\s+", "", spoken, flags=re.IGNORECASE)
        return (spoken or "Reminder", due)

    # 3) Bare clock time: "at 6pm", "17:30"
    clock = re.search(
        r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", cleaned, flags=re.IGNORECASE
    )
    if clock:
        hour = int(clock.group(1)) % 12
        minute = int(clock.group(2) or 0)
        if clock.group(3).lower() == "pm":
            hour += 12
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if due <= now:
            due += timedelta(days=1)
        spoken = (cleaned[: clock.start()] + cleaned[clock.end() :]).strip(" ,.")
        spoken = re.sub(r"\s+(?:at|by|on|to)$", "", spoken, flags=re.IGNORECASE)
        return (spoken or "Reminder", due)

    return (cleaned, None)


def extract_time_phrase(text: str) -> tuple[str, str]:
    """Best-effort split of a task and its time phrase (used for messages)."""
    lowered = text.lower()
    for token in (" at ", " on ", " in ", " tomorrow", " tonight", " by "):
        index = lowered.find(token)
        if index > 0:
            return text[:index].strip(" ,."), text[index:].strip()
    return text.strip(), ""
