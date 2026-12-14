"""Turn Markdown answers into short, natural-sounding speech."""
from __future__ import annotations

import re

_CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`]*)`")
_MD_LINK = re.compile(r"\[([^\]]+)\]\((?:[^)]+)\)")
_URL = re.compile(r"https?://\S+")
_CITATION = re.compile(r"\[\d+\]")
_MD_CHARS = re.compile(r"[*_#>~|]")
_BULLET = re.compile(r"^\s*[-•]\s*", re.MULTILINE)
_SPACES = re.compile(r"\s+")


def clean_for_speech(text: str, max_chars: int = 420) -> str:
    if not text:
        return ""
    value = _CODE_FENCE.sub(" ", text)
    value = _MD_LINK.sub(r"\1", value)
    value = _INLINE_CODE.sub(r"\1", value)
    value = _URL.sub("", value)
    value = _CITATION.sub("", value)
    value = _BULLET.sub("", value)
    value = _MD_CHARS.sub("", value)
    value = value.replace("—", ", ").replace("–", ", ")
    value = _SPACES.sub(" ", value).strip()

    if len(value) <= max_chars:
        return _ensure_period(value)

    # cut at the last sentence boundary before the limit
    window = value[: max_chars + 60]
    boundaries = [m.end() for m in re.finditer(r"[.!?](?:\s|$)", window)]
    if boundaries:
        cut = max(b for b in boundaries if b <= max_chars) if any(b <= max_chars for b in boundaries) else boundaries[0]
        value = window[:cut].strip()
    else:
        value = window[:max_chars].rsplit(" ", 1)[0]
    return _ensure_period(value)


def _ensure_period(text: str) -> str:
    text = text.strip()
    if text and text[-1] not in ".!?":
        text += "."
    return text


def plain(text: str) -> str:
    """Light cleanup for notifications."""
    return _SPACES.sub(" ", _MD_CHARS.sub("", text)).strip()
