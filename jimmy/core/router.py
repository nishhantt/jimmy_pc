"""Fast, deterministic intent routing.

The common commands never touch an LLM.  Routing is deliberately forgiving:
filler words, extra politeness and broken word order are normalised away before
matching, and app names are fuzzy-matched later by :mod:`jimmy.core.apps`.
"""
from __future__ import annotations

import difflib
import re
from typing import Any

from .models import Intent
from .apps import (
    FOLDERS,
    SITE_PAGES,
    resolve_web_target,
    site_page_target,
    site_search_url,
    web_app_url,
)
from .calc import looks_like_math
from .timeparse import parse_duration

_APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"'})
_PUNCT = re.compile(r"[^\w\s:./?&=+%*()^-]")
_SPACES = re.compile(r"\s+")

_WAKE = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|yo)\s+)?jimmy\b[\s,!.:;]*", re.IGNORECASE)
_POLITE = [
    re.compile(r"^(?:please+|plz+|pls+|plss+|plzz+|plese|pleas|plis|pliz)\s+", re.IGNORECASE),
    re.compile(r"^(?:can|could|would|will)\s+you(?:\s+please)?\s+", re.IGNORECASE),
    re.compile(r"^would\s+you\s+mind\s+", re.IGNORECASE),
    re.compile(r"^i\s+(?:want|need|would\s+like)\s+(?:you\s+)?to\s+", re.IGNORECASE),
    re.compile(r"^i\s+(?:want|need)\s+", re.IGNORECASE),
    re.compile(r"^(?:help\s+me|let'?s|lets)\s+", re.IGNORECASE),
    re.compile(r"^(?:just\s+)?(?:quickly\s+)?", re.IGNORECASE),  # harmless no-op guard
]
_TAIL = re.compile(r"\s+(?:please+|plz+|pls+|plese|pleas|for\s+me|now|right\s+now)$", re.IGNORECASE)

_QUESTION = re.compile(
    r"^(?:what|whats|who|whos|whom|whose|when|whens|where|wheres|why|hows|how|which|"
    r"is|are|was|were|do|does|did|can|could|should|would|will|tell me|explain|define|"
    r"describe|compare|translate|summari[sz]e|give me|list|show me)\b"
)

_TIME_RE = re.compile(
    r"^(?:what(?: is|s)?\s+(?:the\s+)?(?:current\s+)?time(?:\s+now)?"
    r"|what\s+time\s+is\s+it|(?:the\s+)?time\s+now|current\s+time"
    r"|tell\s+me\s+(?:the\s+)?time|time)$"
)
_DATE_RE = re.compile(
    r"^(?:what(?: is|s)?\s+(?:the\s+)?(?:todays?\s+)?date(?:\s+today)?"
    r"|what\s+date\s+is\s+it|what\s+day\s+is\s+it(?:\s+today)?"
    r"|what(?: is|s)?\s+today|(?:todays?\s+)?date|tell\s+me\s+(?:the\s+)?date)$"
)

_MIC_RE = re.compile(
    r"\b(?:mic|microphone)\b.*"
    r"\b(?:not\s+work\w*|work\w*|problem|broken|check|test|status|fix|unmute|"
    r"can'?t|can\s*not|hear|level|input|quiet)\b"
    r"|\b(?:check|test|fix|unmute|repair)\b.*\b(?:mic|microphone|input)\b"
    r"|^(?:microphone|mic)$"
)

_HEALTH_RE = re.compile(
    r"(?:\b(?:my|the)\s+)?\b(?:pc|computer|laptop|system)\b.*"
    r"\b(?:slow|sluggish|laggy|lagging|hanging|freez\w*|performance|health|status|"
    r"doing|overheat\w*|noisy)\b"
    r"|\b(?:cpu|ram|memory|disk|storage|battery)\b.*"
    r"\b(?:usage|status|space|level|health|percent|percentage|free|left|full|remaining)\b"
    r"|\bhow much\b.*\b(?:ram|memory|space|storage|battery)\b.*"
    r"|\b(?:hows?|how\s+is|check)\s+(?:my\s+|the\s+)?(?:pc|computer|laptop|system|battery|ram|memory|disk|storage)\b"
    r"|^(?:system status|pc status|computer status|battery|battery level|battery percent|"
    r"disk space|storage space|ram usage|cpu usage|memory usage|system info|pc info|performance|check battery)$"
)

_PC_SPECS_RE = re.compile(
    r"\b(?:specs?|specifications?|hardware\s+(?:info|details|specs?)|"
    r"(?:my|the|this)\s+hardware|system info|pc info|computer info|device info)\b"
    r"|^(?:what|which)\s+(?:cpu|processor|gpu|graphics(?:\s+card)?|ram|memory)"
    r"(?:\s+(?:do\s+i\s+have|have\s+i\s+got|am\s+i\s+running|"
    r"is\s+in\s+(?:my|this|the)\s+(?:pc|computer|laptop)|"
    r"does\s+(?:my|this|the)\s+(?:pc|computer|laptop)\s+have))?$"
    r"|^how\s+much\s+(?:ram|memory)\s+(?:do\s+i\s+have|have\s+i\s+got|"
    r"is\s+in\s+(?:my|this|the)\s+(?:pc|computer|laptop))$"
    r"|^what(?:'?s| is)\s+inside\s+(?:my\s+|this\s+|the\s+)?(?:pc|computer|laptop)$"
)
_GAME_MODE_RE = re.compile(
    r"^(?:enable|turn\s+on|activate|switch\s+to|start|use)\s+(?:the\s+)?"
    r"(?:game|gaming|gamer)\s+mode$"
    r"|^(?:game|gaming|gamer)\s+mode$"
    r"|^(?:enable|turn\s+on|activate|switch\s+to)\s+(?:the\s+)?"
    r"(?:high\s+performance|performance|gaming)\s+(?:mode|plan)$"
    r"|^(?:boost|optimize|optimise|speed\s+up|maximize|maximise|tune\s+up)\s+"
    r"(?:my\s+|the\s+|this\s+)?(?:pc|computer|laptop|system|performance|gaming)"
    r"(?:\s+performance|\s+for\s+gaming)?$"
    r"|^(?:make|get)\s+(?:my\s+|the\s+|this\s+)?(?:pc|computer|laptop|system)\s+"
    r"(?:faster|fast|smoother)$"
    r"|^(?:high\s+performance|performance|gaming)\s+(?:mode|plan)$"
)
_RUN_POWERSHELL_RE = re.compile(
    r"^(?:run|execute|start)\s+(?:a\s+|the\s+)?(?:powershell|ps|shell|terminal)\s+"
    r"(?:command\s+)?(?:to\s+)?[:\s]*(.+)$"
    r"|^(?:powershell|ps)\s*[:\-]\s*(.+)$"
    r"|^run\s+(?:this\s+)?command\s*[:\-]\s*(.+)$",
    re.IGNORECASE,
)

_WEATHER_RE = re.compile(
    r"^(?:whats? (?:the )?|hows? (?:the )?|how is (?:the )?|tell me (?:the )?|"
    r"look\s+up\s+(?:the\s+)?|check\s+(?:the\s+)?)?"
    r"(?:weather|temperature)(?:\s+(?:in|at|for)\s+(.+?))?$"
    r"|^(?:weather|temperature)\s+(?:in|at|for\s+)?(.+)$"
)

_HELP_RE = re.compile(
    r"^(?:help|help me|commands|what can you do|what can u do|what all can you do|what do you do|what do u do|how (?:do|can) i use you|"
    r"what are your commands|capabilities)$"
)

_THANKS_RE = re.compile(r"^(?:thanks|thank you|thx|ty|great|nice|good job|well done|awesome)$")

_STOP_RE = re.compile(
    r"^(?:stop|stop it|stop now|stop talking|shut up|be quiet|quiet|cancel|"
    r"never mind|nevermind|abort|that s all|thats all)$"
)

_ASSISTANT_MUTE_RE = re.compile(
    r"^(?:mute|silence)\s+(?:yourself|your voice|you)$|^(?:voice off|be silent)$"
)
_ASSISTANT_UNMUTE_RE = re.compile(
    r"^(?:unmute|speak)\s+(?:yourself|your voice|you)$|^(?:voice on|you can talk|speak again)$"
)

_CANCEL_SHUTDOWN_RE = re.compile(
    r"^(?:cancel|abort|stop)\s+(?:the\s+)?(?:shutdown|shut\s*down)$|^cancel shutdown$"
)

_SHUTDOWN_RE = re.compile(
    r"^(?:(?:shut\s*down|shutdown|power\s*off|turn\s*off|switch\s*off|close|close\s+down)\s+"
    r"(?:the\s+|my\s+)?(?:pc|computer|laptop|system|machine|windows)\b.*"
    r"|(?:shut\s*down|shutdown|power\s*off)|"
    r"(?:pc|computer|laptop|system)\s+(?:off|shutdown|shut\s*down)|"
    r"off\s+(?:the\s+)?(?:pc|computer|laptop|system)|"
    r"close\s+(?:the\s+)?(?:pc|computer|laptop|system))$"
)
_RESTART_RE = re.compile(
    r"^(?:restart|reboot|reset)(?:\s+(?:the\s+|my\s+)?(?:pc|computer|laptop|system|windows))?$"
)
_SLEEP_RE = re.compile(
    r"^(?:sleep|suspend|hibernate|"
    r"put\s+(?:the\s+|my\s+)?(?:pc|computer|laptop)\s+to\s+sleep|"
    r"send\s+(?:the\s+|my\s+)?(?:pc|computer|laptop|system)\s+to\s+sleep|"
    r"sleep\s+(?:the\s+|my\s+)?(?:pc|computer|laptop|system))$"
)
_LOCK_RE = re.compile(r"^(?:lock|lock\s+(?:the\s+|my\s+)?(?:pc|computer|laptop|screen|system))$")
_LOGOFF_RE = re.compile(r"^(?:log\s*off|sign\s*out|logout|sign\s+me\s+out)$")

_RECYCLE_RE = re.compile(
    r"^(?:empty|clear|clean|delete|wipe)\s+(?:the\s+|my\s+)?(?:recycle\s*bin|recyclebin|trash|bin)$"
)

_CLEAN_RE = re.compile(
    r"\b(?:clean|cleanup|clean up|clear|free|wipe|remove|delete|scan|check|analy[sz]e)\b.*"
    r"\b(?:pc|computer|laptop|system|temp|temporary|junk|cache|files|space|storage|disk|"
    r"garbage|clutter|recycle)\b"
    r"|\bfree up (?:some )?space\b"
    r"|\bmake (?:my |the )?(?:pc|computer|laptop)\s+(?:faster|fast|quick)\b"
    r"|\bspeed up (?:my |the )?(?:pc|computer|laptop)\b"
    r"|\bpc cleanup\b"
)
_CLEAN_SCAN_RE = re.compile(r"\b(?:scan|check|analy[sz]e|how much|what can i|what can be)\b")

_SCREENSHOT_RE = re.compile(
    r"^(?:(?:take|capture|grab|save)\s+(?:a\s+)?)?(?:screenshot|screen shot|screen capture)"
    r"(?:\s+of\s+(?:this|that|the\s+screen|my\s+screen))?$"
    r"|^(?:capture|grab)\s+(?:my|the)\s+screen$"
)

_CLIP_READ_RE = re.compile(
    r"^(?:whats? (?:on )?my clipboard|read (?:my |the )?clipboard|"
    r"show (?:me )?(?:my |the )?clipboard|clipboard|whats? in my clipboard)$"
)
_CLIP_SUM_RE = re.compile(
    r"^(?:summari[sz]e|summarise)\s+(?:(?:my|the)\s+clipboard|(?:this|that))$"
)
_CLIP_FIX_RE = re.compile(
    r"^(?:fix|correct|improve|rewrite)\s+(?:(?:my|the)\s+clipboard|(?:my|the)\s+grammar|"
    r"grammar|spelling|writing)$"
)
_CLIP_CLEAR_RE = re.compile(r"^(?:clear|empty)\s+(?:my |the )?clipboard$")
_CLIP_COPY_RE = re.compile(r"^copy\s+(.+?)(?:\s+to\s+(?:the\s+)?clipboard)?$", re.IGNORECASE)
_COPY_FILE_RE = re.compile(
    r"^copy\s+(?:the\s+)?(?:file\s+)?(.+?)\s+to\s+(?:the\s+|my\s+)?(.+)$", re.IGNORECASE
)
_MOVE_FILE_RE = re.compile(
    r"^move\s+(?:the\s+)?(?:file\s+)?(.+?)\s+to\s+(?:the\s+|my\s+)?(.+)$", re.IGNORECASE
)
_RENAME_FILE_RE = re.compile(
    r"^rename\s+(?:the\s+)?(?:file\s+)?(.+?)\s+to\s+(.+)$", re.IGNORECASE
)

_NOTES_LIST_RE = re.compile(
    r"^(?:show|list|read|open|tell me|what are)\s+(?:me\s+)?(?:my\s+|all\s+)?notes$"
)
_NOTES_CLEAR_RE = re.compile(r"^(?:clear|delete|remove|erase)\s+(?:all\s+)?(?:my\s+)?notes$")
_NOTE_ADD_RE = re.compile(
    r"^(?:take|make|write|add|create|save)\s+(?:a\s+)?note"
    r"(?:\s+(?:that|saying|about|which says))?\s*[:,-]?\s*(.+)$"
)
_NOTE_ADD_EMPTY_RE = re.compile(r"^(?:take|make|write|add|create|save)\s+(?:a\s+)?note$")
_REMEMBER_RE = re.compile(r"^(?:remember|note)\s+(?:that\s+)?(.+)$")

_SUBTITLE_WORD = re.compile(r"\b(?:subtitles?|subs?|srt)\b", re.IGNORECASE)
_SUBTITLE_REQUEST_VERB = re.compile(
    r"\b(?:download|get|fetch|grab|save|bring|pull|find|search(?:\s+for)?|need|want)\b",
    re.IGNORECASE,
)
_SUBTITLE_INFO_RE = re.compile(
    r"\bwhere\s+(?:is|are)\s+(?:the\s+|my\s+|that\s+)?(?:subtitle|subtitles|subs|srt)(?:\s+file)?"
    r"|\bwhere\s+did\s+you\s+(?:save|put|download|keep)\b"
    r"|\bdid\s+you\s+(?:actually\s+)?(?:download|save|get|fetch)\b.*\b(?:subtitle|subtitles|subs|srt)\b"
    r"|\b(?:show|give|tell)\s+(?:me\s+)?(?:the\s+|its\s+)?(?:subtitle\s+)?(?:file\s+)?path\b"
    r"|\b(?:open|show)\s+(?:the\s+|my\s+)?(?:subtitle|subs|srt)(?:\s+file)?\s+"
    r"(?:in|on)\s+(?:explorer|folder|downloads)\b"
    r"|\b(?:open|show)\s+(?:the\s+|my\s+)?(?:subtitle|subs|srt)\s+folder\b",
    re.IGNORECASE,
)
_SUBTITLE_RETIME_RE = re.compile(
    r"\b(?:shift|offset|delay|advance|move)\s+(?:the\s+|my\s+)?(?:subtitle|subtitles|subs|srt|file|it)"
    r"\s+(?:by\s+)?([+-]?\d+(?:\.\d+)?)\s*(?:seconds?|secs?|s)\b"
    r"|\b(?:subtitle|subtitles|subs)\s+(?:are\s+)?(?:out\s+of\s+sync|late|early)\s+"
    r"(?:by\s+)?([+-]?\d+(?:\.\d+)?)\s*(?:seconds?|secs?|s)\b"
    r"|\bsync\s+(?:the\s+)?(?:subtitle|subtitles|subs)\s+(?:by\s+)?"
    r"([+-]?\d+(?:\.\d+)?)\s*(?:seconds?|secs?|s)\b",
    re.IGNORECASE,
)
_SUBTITLE_FOLLOW_UP_RE = re.compile(
    r"^(?:wait\s+)?(?:where\s+is\s+(?:it|the\s+file|that\s+file)"
    r"|show\s+me\s+(?:its\s+|the\s+)?path"
    r"|(?:open|show)\s+(?:the\s+)?(?:folder|downloads)"
    r"|did\s+you\s+(?:actually\s+)?(?:download|save|get)\b"
    r"|i\s+(?:can'?t|couldn'?t|could\s+not|cannot|don'?t)\s+"
    r"(?:find|see|locate)\s+(?:(?:the|my)\s+)?(?:f\w*|sub\w*|srt|it))",
    re.IGNORECASE,
)
_LANGUAGE_WORDS = (
    "hindi", "english", "tamil", "telugu", "malayalam", "bengali", "marathi",
    "punjabi", "urdu", "arabic", "spanish", "french", "german", "italian",
    "portuguese", "russian", "turkish", "indonesian", "japanese", "korean", "chinese",
)
_LANGUAGE_ALT = "|".join(_LANGUAGE_WORDS)


def _extract_language(text: str) -> str:
    for word in _LANGUAGE_WORDS:
        if re.search(rf"\b{word}\b", text, re.IGNORECASE):
            return word
    return ""


def _clean_movie(title: str) -> str:
    value = title
    value = re.split(
        rf"\s+(?:in|into|with|using)\s+(?:the\s+)?(?:language\s+)?(?:{_LANGUAGE_ALT})\b",
        value,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    value = re.split(
        r"\s+language\s+(?:should\s+be|is|must\s+be)\s+\w+", value, maxsplit=1, flags=re.IGNORECASE
    )[0]
    value = re.split(
        r"\s+(?:best\s+)?(?:synced|sync|quality|subtitle|subtitles|file)\b",
        value,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    value = re.sub(
        r"\b(?:the\s+movie|the\s+film|movie|film|please|pls|plz|for\s+me|asap)\b",
        " ",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(r"\b(?:19|20)\d{2}\b", " ", value)
    value = re.sub(r"[^A-Za-z0-9'&:.\- ]+", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" .-")
    return value


def parse_subtitle_request(text: str) -> dict[str, Any] | None:
    """Parse "download hindi subtitles for <movie>" into intent arguments."""
    if not _SUBTITLE_WORD.search(text):
        return None
    if _SUBTITLE_INFO_RE.search(text) or _SUBTITLE_RETIME_RE.search(text):
        return None
    if not _SUBTITLE_REQUEST_VERB.search(text):
        bare = re.match(
            rf"^(?:(?:{_LANGUAGE_ALT})\s+)?(?:subtitles?|subs?|srt)\b", text, re.IGNORECASE
        )
        if not bare:
            return None

    language = _extract_language(text)
    year_match = re.search(r"\b((?:19|20)\d{2})\b", text)
    title = ""

    patterns = (
        rf"^(?:download|get|fetch|grab|save|bring|pull|find)\s+(?:me\s+)?"
        rf"(?:a\s+|an\s+|the\s+)?(?:(?:{_LANGUAGE_ALT})\s+)?(?:subtitles?|subs?|srt)"
        rf"(?:\s+file)?(?:\s+(?:for|of))?\s+(.+)$",
        r"^(?:subtitles?|subs?|srt)\s+(?:file\s+)?(?:for|of)\s+"
        r"(?:the\s+)?(?:movie|film|show|series)?\s*(.+)$",
        rf"^(?:{_LANGUAGE_ALT})\s+(?:subtitles?|subs?|srt)\s+(?:file\s+)?(?:for|of)\s+"
        r"(?:the\s+)?(?:movie|film|show|series)?\s*(.+)$",
        rf"^(.+?)\s+(?:{_LANGUAGE_ALT})\s+(?:subtitles?|subs?|srt)\b",
        r"^(.+?)\s+(?:subtitles?|subs?|srt)\s*$",
    )
    command_words = {
        "download", "get", "fetch", "grab", "save", "bring", "pull", "find",
        "search", "subtitle", "subtitles", "subs", "srt", "file",
    }
    for pattern in patterns:
        match = re.match(pattern, text, re.IGNORECASE)
        if match:
            title = _clean_movie(match.group(1))
            if title and title.lower() not in command_words:
                break
            title = ""

    return {
        "movie": title,
        "language": language or "english",
        "year": int(year_match.group(1)) if year_match else None,
    }


def is_subtitle_follow_up(text: str) -> bool:
    """True for "where is it / show its path" style follow-ups."""
    return bool(_SUBTITLE_FOLLOW_UP_RE.match(text.strip()))

_REMINDERS_LIST_RE = re.compile(
    r"^(?:show|list|read|tell me|what are)\s+(?:me\s+)?(?:my\s+|all\s+)?reminders$"
)
_REMINDER_ADD_RE = re.compile(
    r"^(?:remind me|set (?:a )?reminder|create (?:a )?reminder|add (?:a )?reminder)\b(.*)$"
)

_TIMER_RE = re.compile(r"^(?:set|start|create)?\s*(?:a\s+)?timer\s+(?:for\s+)?(.+)$|^(.+?)\s+timer$")
_TIMER_CANCEL_RE = re.compile(
    r"^(?:cancel|stop|clear|delete|remove|kill)\s+(?:my\s+|the\s+|all\s+)*"
    r"(?P<what>timers?|alarms?|reminders?)$"
    r"|^(?:cancel|stop|clear)\s+(?:all\s+)?(?:my\s+)?(?P<what2>timers?|alarms?|reminders?)$"
)

_ALARM_RE = re.compile(
    r"^(?:set|create|make|put)\s+(?:an?\s+)?alarm\b\s*(?:for|at|in)?\s*(.*)$"
    r"|^alarm\s+(?:for|at|in)\s+(.+)$"
)

_CREATE_FOLDER_RE = re.compile(
    r"^(?:create|make|add|new)\s+(?:a\s+|an\s+|the\s+)?(?:new\s+)?"
    r"(?:folder|directory)\b(.*)$"
)

# Things Jimmy deliberately does not do. Matching these keeps the language model
# from pretending an email was sent, a file was deleted, or a meeting was booked.
_TELEGRAM_ALERT_RE = re.compile(
    r"^notify me(?: on| via)?(?: my)? phone\s*(?P<tail1>.*)$"
    r"|^(?:send|push)(?:\s+(?P<text>.+?))?\s+to\s+(?:my\s+)?phone\s*(?P<tail2>.*)$",
    re.IGNORECASE,
)
_UNSUPPORTED_MESSAGE_RE = re.compile(
    r"^(?:send|post|tweet|email|mail|message|text|dm|whatsapp|telegram|call)\b"
)
_UNSUPPORTED_PRINT_RE = re.compile(r"^(?:print|photocopy)\b")
_UNSUPPORTED_SCAN_RE = re.compile(r"^(?:scan|ocr)\b")
_UNSUPPORTED_RECORD_RE = re.compile(
    r"^(?:record|start\s+recording|screen\s+record(?:ing)?|"
    r"start\s+(?:a\s+)?screen\s+recording)\b"
)
_UNSUPPORTED_PHOTO_RE = re.compile(
    r"^(?:take|capture|click|snap)\s+(?:a\s+|one\s+)?(?:photo|picture|selfie|pic)\b"
)
_UNSUPPORTED_ORDER_RE = re.compile(
    r"^(?:order|book|buy|purchase)\s+(?:me\s+)?(?:a\s+|an\s+|some\s+|the\s+)?"
    r"(?:pizza|food|groceries|grocery|cab|taxi|ride|flight|train|ticket|tickets|hotel|"
    r"movie\s+tickets?|table)\b"
)
_DELETE_TRACKED_RE = re.compile(
    r"^(?:delete|remove|clean|clear|wipe)\s+(?:them|these|those|it|the\s+files|"
    r"these\s+files|those\s+files|the\s+junk|this\s+junk|all\s+of\s+them)$"
)
_UNSUPPORTED_DESTRUCTIVE_RE = re.compile(
    r"^(?:delete|erase|wipe|format|shred)\b.*"
    r"\b(?:file|files|folder|folders|directory|directories|drive|disk|partition|"
    r"system32|windows|downloads|documents|desktop|pictures|videos|music|recycle\s*bin)\b"
    r"|^format\b"
)
_UNSUPPORTED_CALENDAR_RE = re.compile(
    r"^(?:schedule|book|create|add|set\s+up)\s+(?:a\s+|an\s+)?(?:meeting|event|appointment)\b"
    r"|^(?:add|put)\b.*\b(?:to|on)\s+(?:my\s+)?calendar\b"
    r"|^(?:what(?:'?s| is)?|show|check)\s+(?:on\s+)?(?:my\s+)?calendar\b"
)

# Questions about the real machine that must never be answered from guesswork.
_IP_QUERY_RE = re.compile(
    r"^(?:what(?:'?s| is)?|show|tell\s+me|get|check|find)\s+(?:me\s+)?(?:my|the)\s+"
    r"(?:public\s+|local\s+|private\s+)?(?:ip|ipv4)\s*(?:address)?$"
    r"|^(?:my\s+)?(?:ip|ipv4)\s*(?:address)?$"
)
_WIFI_PASSWORD_RE = re.compile(
    r"^(?:what(?:'?s| is)?|show|tell\s+me|get|find)\s+(?:me\s+)?(?:my|the)\s+"
    r"(?:wifi|wi\s?fi|wlan|wireless)\s+(?:password|pass|passkey|key)$"
    r"|^(?:my\s+)?(?:wifi|wi\s?fi|wlan|wireless)\s+(?:password|pass|passkey|key)$"
)
_PAGE_SUMMARY_RE = re.compile(
    r"^(?:summari[sz]e|sum\s+up|give\s+me\s+a\s+summary\s+of)\s+"
    r"(?:this|the|that)\s+(?:page|webpage|web\s+page|article|website|site|tab)$"
    r"|^(?:summari[sz]e|sum\s+up|read|explain)\s+(?:the\s+)?"
    r"(?:page|webpage|article|website|site|tab)\s+(?:i'?m\s+)?"
    r"(?:looking\s+at|on\s+my\s+screen|open|in\s+my\s+browser)$"
    r"|^(?:read|summari[sz]e)\s+(?:the\s+)?(?:page|tab)\s+(?:in|on)\s+my\s+(?:browser|screen)$"
)
_TRANSLATE_RE = re.compile(r"^(?:translate|how\s+do\s+(?:you|i)\s+say)\b")

_BATTERY_RE = re.compile(
    r"^(?:what(?:'?s| is)?\s+(?:my\s+|the\s+)?battery(?:\s+(?:level|percentage|percent|status))?"
    r"|battery(?:\s+(?:level|percentage|percent|status))?"
    r"|how\s+much\s+battery(?:\s+(?:is\s+left|do\s+i\s+have|left))?"
    r"|remaining\s+battery|check\s+(?:my\s+|the\s+)?battery"
    r"|how\s+is\s+(?:my\s+|the\s+)?battery)$"
)
_NETWORK_STATUS_RE = re.compile(
    r"^(?:am\s+i\s+(?:online|connected(?:\s+to\s+(?:the\s+)?(?:wi\s?fi|wlan|network))?)"
    r"|is\s+(?:my\s+|the\s+)?(?:internet|wi\s?fi|wlan|network)\s+(?:working|connected|up|on)"
    r"|which\s+(?:wi\s?fi|wlan|network)\s+am\s+i\s+(?:on|connected\s+to)"
    r"|(?:wi\s?fi|wlan|network)\s+(?:status|connection)"
    r"|(?:check|show)\s+(?:my\s+|the\s+)?(?:wi\s?fi|wlan|network|internet)(?:\s+status)?)$"
)
_TEMPERATURE_RE = re.compile(
    r"^(?:what(?:'?s| is)?\s+(?:the\s+)?|check\s+(?:the\s+)?|show\s+(?:me\s+)?(?:the\s+)?)"
    r"(?:cpu|gpu|processor|graphics|system)\s+temp(?:erature)?$"
    r"|^(?:cpu|gpu)\s+temp(?:erature)?$"
)
_LAST_DOWNLOAD_RE = re.compile(
    r"^(?:open|show|find)\s+(?:my\s+|the\s+)?(?:last|latest|most\s+recent)\s+"
    r"(?:download(?:ed)?\s+file|download|file\s+i\s+downloaded)$"
    r"|^(?:open|show)\s+(?:the\s+)?last\s+download$"
    r"|^(?:open|show)\s+(?:my\s+|the\s+)?recent\s+downloads?$"
)
_SEARCH_FILES_RE = re.compile(
    r"^(?:search|look)\s+(?:in\s+)?(?:my\s+|the\s+)?(?:files?|computer|pc)\s+for\s+(.+)$"
    r"|^(?:search|look)\s+for\s+(?:a\s+)?file\s+(?:named\s+|called\s+)?(.+)$"
)

_CLOSE_WINDOW_RE = re.compile(
    r"^(?:close|shut)\s+(?:the\s+|this\s+|current\s+|active\s+)?(?:window|app|application)$"
)
_MINIMIZE_WINDOW_RE = re.compile(
    r"^(?:minimi[sz]e|minimise)\s+(?:the\s+|this\s+|current\s+|active\s+)?(?:window|app|application)$"
)
_MAXIMIZE_WINDOW_RE = re.compile(
    r"^(?:maximi[sz]e|maximise)\s+(?:the\s+|this\s+|current\s+|active\s+)?(?:window|app|application)$"
)
_NEXT_WINDOW_RE = re.compile(
    r"^(?:switch|go|move)\s+(?:to\s+)?(?:the\s+)?(?:next\s+|another\s+)?(?:window|app|application)$"
    r"|^(?:next|another)\s+(?:window|app|application)$"
    r"|^(?:alt\s*tab|switch\s+windows?|switch\s+apps?)$"
)
_PREV_WINDOW_RE = re.compile(
    r"^(?:switch|go|move)\s+(?:to\s+)?(?:the\s+)?(?:previous|last|prev)\s+(?:window|app|application)$"
    r"|^(?:previous|last)\s+(?:window|app|application)$"
    r"|^(?:alt\s*shift\s*tab|switch\s+back)$"
)
_TASK_VIEW_RE = re.compile(
    r"^(?:task\s+view|show\s+task\s+view|open\s+task\s+view"
    r"|(?:show|view)\s+(?:me\s+)?(?:all\s+|open\s+|my\s+)?windows?"
    r"|window\s+overview)$"
)

_POWER_DELAY_RE = re.compile(
    r"^(?P<action>shut\s*down|shutdown|power\s+off|"
    r"turn\s+off\s+(?:the\s+|my\s+)?(?:pc|computer|laptop)|"
    r"restart|reboot)\s+(?:in|after)\s+(?P<delay>.+)$"
)
_SCREEN_OFF_RE = re.compile(
    r"^(?:turn\s+off|switch\s+off|blank)\s+(?:the\s+|my\s+)?(?:screen|display|monitor)$"
    r"|^(?:screen|display|monitor)\s+off$"
)

_VOLUME_SET_RE = re.compile(
    r"^(?:set|change|make|put|turn)?\s*(?:the\s+)?(?:system\s+|pc\s+)?"
    r"(?:volume|sound|audio)\s*(?:to|at)?\s*(\d{1,3}|zero|ten|twenty|thirty|forty|fifty|"
    r"sixty|seventy|eighty|ninety|hundred|max|maximum|full|half|min|minimum|low|high|mute|silent)"
    r"\s*(?:percent|%)?$"
)
_VOLUME_UP_RE = re.compile(
    r"^(?:turn\s+(?:the\s+)?volume\s+up|volume\s+up|increase\s+(?:the\s+)?volume|"
    r"raise\s+(?:the\s+)?volume|louder|make\s+it\s+louder|sound\s+up|turn\s+it\s+up)$"
)
_VOLUME_DOWN_RE = re.compile(
    r"^(?:turn\s+(?:the\s+)?volume\s+down|volume\s+down|decrease\s+(?:the\s+)?volume|"
    r"lower\s+(?:the\s+)?volume|quieter|make\s+it\s+quieter|sound\s+down|turn\s+it\s+down)$"
)
_VOLUME_MUTE_RE = re.compile(r"^(?:mute|mute\s+(?:the\s+)?(?:volume|sound|audio)|silence|turn off the sound)$")
_VOLUME_UNMUTE_RE = re.compile(
    r"^(?:unmute|unmute\s+(?:the\s+)?(?:volume|sound|audio)|unsilence|turn on the sound)$"
)
_VOLUME_QUERY_RE = re.compile(
    r"^(?:what(?: is|s)?\s+(?:the\s+|my\s+)?(?:current\s+)?(?:volume|sound|audio)(?:\s+level)?"
    r"|(?:current\s+)?(?:volume|sound|audio)(?:\s+level)?|how\s+loud\s+is\s+it)$"
)
_VOLUME_ALT_RE = re.compile(
    r"^(max|maximum|full|half|min|minimum|low|high|\d{1,3})\s+"
    r"(?:percent\s+)?(?:volume|sound|audio)$"
)
_VOLUME_DELTA_RE = re.compile(
    r"^(?:increase|raise|turn\s+up|decrease|lower|turn\s+down|reduce)\s+"
    r"(?:the\s+)?(?:volume|sound|audio)\s+by\s+(\d{1,3})\s*(?:percent|%)?$"
)
_VOLUME_TOGGLE_RE = re.compile(
    r"^(?:toggle\s+(?:the\s+)?(?:mute|sound|volume|audio)|mute\s+toggle)$"
)

_BRIGHT_SET_RE = re.compile(
    r"^(?:set|change|make|put)?\s*(?:the\s+)?(?:screen\s+|display\s+)?brightness\s*"
    r"(?:to|at)?\s*(\d{1,3}|max|maximum|full|half|min|minimum|low|high)\s*(?:percent|%)?$"
)
_BRIGHT_UP_RE = re.compile(
    r"^(?:increase|raise|turn up)\s+(?:the\s+)?(?:screen\s+|display\s+)?brightness$|"
    r"^turn\s+(?:the\s+)?(?:screen\s+|display\s+)?brightness\s+up$|"
    r"^(?:brightness\s+up)$|"
    r"^(?:brighten|brighten\s+(?:the\s+)?(?:screen|display)|brighter|"
    r"make\s+(?:it|(?:the\s+)?(?:screen|display))\s+brighter)$"
)
_BRIGHT_DOWN_RE = re.compile(
    r"^(?:decrease|lower|turn down|reduce)\s+(?:the\s+)?(?:screen\s+|display\s+)?brightness$|"
    r"^turn\s+(?:the\s+)?(?:screen\s+|display\s+)?brightness\s+down$|"
    r"^(?:brightness\s+down)$|"
    r"^(?:dim|dim\s+(?:the\s+)?(?:screen|display)|dimmer|"
    r"make\s+(?:it|(?:the\s+)?(?:screen|display))\s+dimmer)$"
)
_BRIGHT_QUERY_RE = re.compile(
    r"^(?:what(?: is|s)?\s+(?:the\s+|my\s+)?(?:current\s+)?(?:screen\s+|display\s+)?brightness(?:\s+level)?"
    r"|(?:current\s+)?(?:screen\s+|display\s+)?brightness(?:\s+level)?)$"
)
_BRIGHT_DELTA_RE = re.compile(
    r"^(?:increase|raise|turn\s+up|decrease|lower|turn\s+down|reduce)\s+"
    r"(?:the\s+)?(?:screen\s+|display\s+)?brightness\s+by\s+(\d{1,3})\s*(?:percent|%)?$"
)
_BRIGHT_ALT_RE = re.compile(
    r"^(max|maximum|full|half|min|minimum|low|high|\d{1,3})\s+"
    r"(?:percent\s+)?(?:screen\s+|display\s+)?brightness$"
)

_MEDIA_PLAY_RE = re.compile(
    r"^(?:resume|pause|play pause|playpause)(?:\s+(?:the\s+)?(?:music|video|song|media))?$"
)
_MUSIC_RE = re.compile(r"^(?:play|start|put on)\s+(?:some\s+|the\s+)?music$")
_MEDIA_NEXT_RE = re.compile(r"^(?:next|skip)(?:\s+(?:the\s+)?(?:song|track|video))?$")
_MEDIA_PREV_RE = re.compile(
    r"^(?:previous|last)(?:\s+(?:a\s+|one\s+)?(?:song|track|video))?$"
    r"|^go\s+back\s+(?:a\s+|one\s+)?(?:song|track|video)$"
)
_MEDIA_STOP_RE = re.compile(r"^(?:stop|end)\s+(?:the\s+)?(?:music|song|video|media)$")
_MEDIA_BARE_PLAY_RE = re.compile(r"^(?:play|resume)$")

_BROWSER_BACK_RE = re.compile(r"^(?:go\s+back|browser\s+back|navigate\s+back|page\s+back)$")
_BROWSER_FORWARD_RE = re.compile(
    r"^(?:go\s+forward|browser\s+forward|navigate\s+forward|forward\s+page|page\s+forward)$"
)
_NEXT_TAB_RE = re.compile(r"^(?:next|switch\s+to\s+(?:the\s+)?next)\s+(?:tab|browser\s+tab)$")
_PREV_TAB_RE = re.compile(
    r"^(?:previous|prev|last|switch\s+to\s+(?:the\s+)?previous)\s+(?:tab|browser\s+tab)$"
)
_REFRESH_PAGE_RE = re.compile(r"^(?:refresh|reload)(?:\s+(?:the\s+)?(?:page|tab|browser))?$")
_REOPEN_TAB_RE = re.compile(
    r"^(?:reopen|re-?open|restore)\s+(?:the\s+)?(?:last\s+|closed\s+)?(?:tab|closed\s+tab)$"
)
_BOOKMARK_PAGE_RE = re.compile(r"^(?:bookmark|save)\s+(?:this\s+|the\s+)?(?:page|tab|site)$")
_FIND_ON_PAGE_RE = re.compile(r"^(?:find|search)\s+(?:on|in)\s+(?:this\s+|the\s+)?(?:page|tab)$")
_ZOOM_IN_RE = re.compile(r"^zoom\s+in$")
_ZOOM_OUT_RE = re.compile(r"^zoom\s+out$")
_ZOOM_RESET_RE = re.compile(r"^(?:reset|actual|normal)\s+zoom$|^zoom\s+(?:reset|100|normal)$")
_PLAY_PRONOUN_RE = re.compile(
    r"^(?:play|resume)\s+(?:that|this|it)(?:\s+again)?$"
    r"|^(?:play|resume)\s+(?:that|this|it)\s+(?:song|track|video)$"
)
_REPEAT_RE = re.compile(
    r"^(?:do\s+(?:it|that|this)\s+again|repeat(?:\s+(?:it|that|this))?|"
    r"try\s+again|again|one\s+more\s+time|"
    r"do\s+the\s+same(?:\s+thing)?(?:\s+again)?)$"
)

_SHOW_DESKTOP_RE = re.compile(
    r"^(?:show|go\s+to|open|bring\s+up)\s+(?:me\s+)?(?:the\s+|my\s+)?(?:desktop|my\s+desktop)$"
    r"|^minimi[sz]e\s+(?:all|everything|all\s+windows|all\s+the\s+windows|all\s+apps|"
    r"the\s+windows|windows|my\s+windows)$"
    r"|^(?:hide|close)\s+(?:all\s+)?windows$"
)

_NEW_TAB_RE = re.compile(
    r"^(?:open\s+)?(?:a\s+)?new\s+(?:browser\s+)?tab$|^open\s+(?:a\s+)?new\s+tab$"
)
_CLOSE_TAB_RE = re.compile(
    r"^(?:close|kill)\s+(?:the\s+)?(?:(?:current|this|active)\s+)?(?:tab|browser\s+tab)$"
)
_PRIVATE_RE = re.compile(
    r"^(?:open|launch|start)\s+(?:a\s+|an\s+|the\s+)?(?:incognito|private|inprivate)"
    r"(?:\s+(?:window|tab|browsing|mode))?$"
    r"|^(?:incognito(?:\s+mode)?|private\s+(?:browsing|window|mode|tab)|inprivate(?:\s+mode)?)$"
)

_DISPLAY_MODE_RE = re.compile(
    r"^(?:(?:enable|disable|turn\s+(?:on|off)|switch\s+(?:on|off)|open)\s+(?:the\s+)?)?"
    r"(?P<what>dark\s+mode|night\s+light)$"
)

_WIFI_RE = re.compile(
    r"^(?:turn|switch)\s+(?:on|off)\s+(?:the\s+)?(?:wi-?fi|wlan)$|"
    r"^(?:turn|switch)\s+(?:the\s+)?(?:wi-?fi|wlan)\s+(?:on|off)$|"
    r"^connect\s+to\s+(?:the\s+)?(?:wi-?fi|wlan)$|"
    r"^(?:restart|reset|reconnect|re-?connect)\s+(?:the\s+)?(?:wi-?fi|wlan|network)$|"
    r"^(?:wi-?fi|wlan)$"
)
_BLUETOOTH_RE = re.compile(
    r"^(?:turn|switch)\s+(?:on|off)\s+(?:the\s+)?bluetooth$|"
    r"^(?:turn|switch)\s+(?:the\s+)?bluetooth\s+(?:on|off)$|^bluetooth$"
)

_YOUTUBE_RE = re.compile(
    r"^(?:youtube|search youtube for|open youtube and search for|open youtube)\s+(.+)$"
)
_OPEN_YT_RE = re.compile(
    r"^(?:search|open|play)\s+(.+?)\s+(?:on|in)\s+youtube$"
)
_SPOTIFY_RE = re.compile(r"^(?:play|search)\s+(.+?)\s+(?:on|in)\s+spotify$")
_GOOGLE_RE = re.compile(
    r"^(?:google|search google for|search on google for|search on google|open google and search for)"
    r"\s+(.+)$"
)
_OPEN_SEARCH_RE = re.compile(
    r"^(?:open|launch)\s+(?:google|chrome|edge|brave|firefox|browser)\s+(?:and\s+)?"
    r"(?:search|google|look up)\s+(?:for\s+)?(.+)$"
)

_BROWSER_WORD = (
    r"(google chrome|microsoft edge|brave browser|opera gx|default browser|"
    r"chrome|edge|firefox|brave|opera|browser)"
)
_OPEN_IN_BROWSER_RE = re.compile(
    rf"^(?:open|launch|start|go to)\s+(?:the\s+)?(.+?)\s+"
    rf"(?:in|on|with|using)\s+(?:the\s+)?{_BROWSER_WORD}$"
)
_OPEN_IN_BROWSER_SEARCH_RE = re.compile(
    rf"^(?:open|launch|start|go to)\s+(?:the\s+)?(.+?)\s+"
    rf"(?:in|on|with|using)\s+(?:the\s+)?{_BROWSER_WORD}\s+and\s+"
    r"(?:search|google|look up)(?:\s+for)?\s+(.+)$"
)
_OPEN_IN_BROWSER_PLAY_RE = re.compile(
    rf"^(?:open|launch|start|go to)\s+(?:the\s+)?(.+?)\s+"
    rf"(?:in|on|with|using)\s+(?:the\s+)?{_BROWSER_WORD}\s+and\s+"
    r"(?:play|put\s+on)\s+(.+)$"
)
_OPEN_AND_SEARCH_RE = re.compile(
    r"^(?:open|launch|start|go to)\s+(?:the\s+)?(.+?)\s+and\s+"
    r"(?:search|google|look up)(?:\s+for)?\s+(.+)$"
)
_OPEN_AND_PLAY_RE = re.compile(
    r"^(?:open|launch|start|go to)\s+(?:the\s+)?(.+?)\s+and\s+"
    r"(?:play|put\s+on)\s+(.+)$"
)
_SHOW_ME_RE = re.compile(r"^show\s+me\s+(?:the\s+|my\s+)?(.+)$")
_PAGE_WORD = r"(?:page|screen|tab|section)"
_OPEN_PAGE_RE = re.compile(
    rf"^(?:open|launch|start|go to|show|bring up)\s+(?:the\s+)?(.+?)\s+{_PAGE_WORD}\s+"
    rf"(?:in|on|of|from|for)\s+(?:the\s+)?(.+)$"
)
_OPEN_PAGE_SHORT_RE = re.compile(
    rf"^(?:open|launch|start|go to|show|bring up)\s+(?:the\s+)?(.+?)\s+{_PAGE_WORD}$"
)
_IN_SITE_OPEN_RE = re.compile(
    rf"^(?:in|on)\s+(?:the\s+)?(.+?)\s+(?:open|launch|start|go to|show|bring up)\s+"
    rf"(?:the\s+)?(.+?)(?:\s+{_PAGE_WORD})?$"
)
_OPEN_X_IN_SITE_RE = re.compile(
    r"^(?:open|launch|start|go to|show)\s+(?:the\s+)?(.+?)\s+"
    r"(?:in|on|of|from)\s+(?:the\s+)?(.+)$"
)
_CONTEXT_SITES = {
    "this",
    "that",
    "it",
    "here",
    "this site",
    "this page",
    "same site",
    "the same site",
}
_CONTEXT_OPEN_RE = re.compile(
    r"^(?:open|show|go\s+to|bring\s+up|launch)\s+(?:the\s+)?"
    r"(?:this|that|it|the\s+same\s+(?:site|page|website)|same\s+(?:site|page|website)|"
    r"current\s+(?:page|tab|site|website)|this\s+(?:page|tab|site|website)|"
    r"that\s+(?:page|tab|site|website))$"
)
_SEARCH_RE = re.compile(
    r"^(?:search(?:\s+(?:the\s+)?(?:web|internet|online))?(?:\s+for)?|"
    r"web\s+search(?:\s+for)?|"
    r"look\s+up|find\s+out(?:\s+about)?|look\s+for)\s+(.+)$"
)
_SEARCH_INTERNET_RE = re.compile(
    r"^(?:search|brows(?:e|er)|google|look\s+up)\s+(?:the\s+)?(?:internet|web|online)$"
    r"|^(?:search|brows(?:e|er))\s+(?:the\s+)?(?:internet|web|online)\s+for\s+me$"
    r"|^(?:perform\s+)?(?:a\s+)?(?:web\s+|internet\s+)?search(?:\s+operations?)?"
    r"\s+(?:on|in)\s+the\s+(?:internet|web)$"
)
_SEARCH_ON_GOOGLE_RE = re.compile(
    r"^(?:search|look\s+up|find)\s+(.+?)\s+(?:on|in|with)\s+google$"
)

_FIND_FILE_RE = re.compile(
    r"^(?:find|locate|search for|look for|where is|where s)\s+(?:the\s+|my\s+)?"
    r"(?:file|folder|document)\s+(?:named\s+|called\s+)?(.+)$"
)
_FIND_FILE_ALT_RE = re.compile(
    r"^(?:find|locate)\s+(.+?)\s+(?:file|folder)$|^where is\s+(?:the\s+|my\s+)?(.+?)\s+(?:file|folder)$"
)
_FIND_FILE_BARE_RE = re.compile(r"^(?:find|locate)\s+([^\s]+)$")
_FIND_FILE_WHERE_RE = re.compile(
    r"^(?:where\s+is|where\s+s|locate)\s+(?:the\s+|my\s+)?(.+\.[a-z0-9]{1,8})$"
)
_FIND_APP_RE = re.compile(
    r"^(?:find|locate|where\s+is|where\s+s)\s+(?:the\s+|my\s+)?(.+?)\s+"
    r"(?:app|application|program|software)"
    r"(?:\s+(?:on|in)\s+(?:my\s+|this\s+|the\s+)?(?:pc|computer|laptop|system|fc))?$"
    r"|^(?:where\s+is|is)\s+(.+?)\s+installed"
    r"(?:\s+(?:on|in)\s+(?:my\s+|this\s+|the\s+)?(?:pc|computer|laptop|system|fc))?$"
    r"|^(?:find|locate)\s+(?!.*\b(?:file|folder|document)\b)(?:the\s+|my\s+)?(.+?)"
    r"\s+(?:on|in)\s+(?:my\s+|this\s+|the\s+)?(?:pc|computer|laptop|system|fc)$"
    r"|^(?:where\s+did|where\s+has)\s+(.+?)\s+(?:get\s+)?install(?:ed)?$"
    r"|^(?:do\s+i\s+have|have\s+i\s+got)\s+(.+?)\s+installed$"
)
_UNINSTALL_RE = re.compile(
    r"^(?:uninstall|remove|get\s+rid\s+of)\s+(?:the\s+|my\s+)?(.+?)"
    r"(?:\s+(?:app|application|program|software))?"
    r"(?:\s+from\s+(?:my\s+|this\s+|the\s+)?(?:pc|computer|laptop|system|fc))?$"
)
_DO_THAT_RE = re.compile(
    r"^(?:you\s+)?(?:do|handle|take\s+care\s+of)\s+(?:it|that|this)(?:\s+for\s+me)?$"
    r"|^(?:go\s+ahead\s+and\s+do\s+it|please\s+do\s+it|do\s+it\s+for\s+me)$"
)
_LIST_FOLDER_RE = re.compile(
    r"^(?:what(?:'?s| is)|whats)\s+(?:in|inside)\s+(?:my\s+|the\s+)?(.+?)"
    r"(?:\s+(?:folder|directory))?$"
)

_OPEN_RE = re.compile(
    r"^(?:open|launch|start|run|show|bring up|go to|pull up|take me to|bring me to|visit)\s+"
    r"(?:the\s+|my\s+)?(.+)$"
)
_REVERSE_OPEN_RE = re.compile(r"^([a-z0-9 .+#_-]{2,32})\s+(?:open|launch|start)$")
_CLOSE_RE = re.compile(
    r"^(?:close|kill|quit|exit|terminate|end|stop)\s+(?:the\s+|my\s+)?(.+)$"
)
_STARTUP_LIST_RE = re.compile(
    r"^(?:list|show)\s+(?:me\s+)?(?:my\s+|the\s+)?startup\s+apps?$"
    r"|^what\s+(?:startup\s+apps|(?:apps|programs)\s+that\s+start\s+with\s+windows)\s+do\s+i\s+have$"
)
_STARTUP_TOGGLE_SUFFIX_RE = re.compile(
    r"^(disable|enable|turn\s+off|turn\s+on)\s+(.+?)\s+(?:from\s+)?(?:starting\s+)?"
    r"(?:at\s+|on\s+|with\s+)?(?:windows\s+)?startup$"
)
_STARTUP_TOGGLE_PREFIX_RE = re.compile(
    r"^(disable|enable|turn\s+off|turn\s+on)\s+startup\s+(?:for\s+)?(.+)$"
)
_END_HEAVY_RE = re.compile(
    r"^(?:end|close|kill|stop)\s+(?:the\s+)?"
    r"(?:heavy|unnecessary|unused|ram\s+eating|memory\s+hogging)\s+(?:apps?|programs?|processes)$"
    r"|^close\s+(?:the\s+)?apps?\s+(?:that\s+)?(?:are\s+)?eating\s+(?:my\s+)?ram$"
    r"|^free\s+up\s+ram\s+by\s+(?:closing|ending)\s+(?:heavy\s+)?(?:apps?|programs?)$"
)
_FOCUS_RE = re.compile(
    r"^(?:switch to|switch|focus on|focus|bring)\s+(?:the\s+|my\s+)?(.+?)"
    r"(?:\s+to\s+(?:the\s+)?front)?$"
)
_QUIT_RE = re.compile(r"^(?:quit|exit|close)\s+jimmy$")

_URL_RE = re.compile(r"^(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[^\s]*)?$", re.IGNORECASE)
_FILE_EXT_RE = re.compile(
    r"\.(?:txt|pdf|docx?|xlsx?|pptx?|csv|png|jpe?g|gif|webp|mp3|mp4|mkv|wav|zip|rar|7z|exe|msi|py|js|ts|json|toml|yaml|yml|md|srt|vtt)$",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    lowered = text.translate(_APOSTROPHES).lower().strip()
    lowered = lowered.replace("'", "")
    lowered = _PUNCT.sub(" ", lowered)
    lowered = _SPACES.sub(" ", lowered).strip()
    lowered = _WAKE.sub("", lowered)
    lowered = _fix_typos(lowered)
    for _ in range(4):
        before = lowered
        lowered = lowered.strip(" ,.?!")
        for pattern in _POLITE:
            lowered = pattern.sub("", lowered)
        lowered = _TAIL.sub("", lowered).strip()
        if lowered == before:
            break
    lowered = _fix_typos(lowered)
    return lowered.strip(" ,.?!")


_TYPO_MAP = {
    "plya": "play", "palay": "play", "paly": "play", "plsy": "play",
    "opne": "open", "oepn": "open", "oenp": "open", "opn": "open",
    "serach": "search", "seach": "search", "saerch": "search", "searhc": "search",
    "clsoe": "close", "clos": "close", "launhc": "launch", "luanch": "launch",
    "unistall": "uninstall", "uninstal": "uninstall", "unistal": "uninstall",
    "unstall": "uninstall", "unisntall": "uninstall",
    "volum": "volume", "voume": "volume", "brighness": "brightness", "brigtness": "brightness",
    "youtub": "youtube", "yotube": "youtube", "youtbe": "youtube", "youtueb": "youtube",
    "googel": "google", "gogle": "google", "goole": "google", "chorme": "chrome", "chrme": "chrome",
    "gihub": "github", "githbu": "github", "whatsaap": "whatsapp", "whastapp": "whatsapp",
    "spotfiy": "spotify", "spoitfy": "spotify", "telegarm": "telegram", "disocrd": "discord",
    "instgram": "instagram", "facebok": "facebook", "wether": "weather", "weater": "weather",
    "setings": "settings", "settigns": "settings", "donwloads": "downloads", "downlods": "downloads",
    "documnets": "documents", "picutres": "pictures", "caluclator": "calculator", "notpad": "notepad",
    "screnshot": "screenshot", "screenshoot": "screenshot", "bluetooh": "bluetooth", "incongnito": "incognito",
    "donwload": "download", "downlaod": "download", "downlod": "download",
    "subtitels": "subtitles", "subtiles": "subtitles", "subtitiles": "subtitles",
    "substitles": "subtitles", "subtitel": "subtitle", "subtitile": "subtitles",
    "sbutitle": "subtitles", "subtittle": "subtitles",
}
_COMMAND_VOCAB = [
    "play", "open", "close", "search", "find", "google", "youtube", "spotify", "volume", "brightness", "mute", "unmute", "pause", "resume", "next", "previous",
    "timer", "reminder", "weather", "screenshot", "lock", "sleep", "shutdown", "restart", "chrome", "edge", "firefox", "whatsapp", "telegram", "discord", "github", "gmail",
    "downloads", "documents", "pictures", "settings", "wifi", "bluetooth", "calculator", "notepad", "folder", "page", "tab", "window", "incognito", "private", "history", "music", "song", "video", "latest", "login", "browser", "launch", "start", "switch", "focus", "type", "copy", "clean", "health", "increase", "decrease", "turn", "set", "check",
    "download", "fetch", "subtitle", "subtitles", "subs", "srt", "sync", "shift", "offset",
]
# Common words that must never be "corrected" into command words.
_SKIP_TYPO = {
    "this", "that", "what", "when", "with", "from", "your", "have", "make", "take", "some",
    "song", "songs", "latest", "hindi", "english", "punjabi", "marathi", "tamil", "telugu",
    "music", "video", "name", "file", "time", "date", "mail", "code", "note", "notes",
    "reminders", "reminder", "pages", "page", "show", "how", "much", "many", "more", "most",
    "make", "made", "to", "do", "does", "is", "are", "was", "were", "my", "me", "ram",
    "cpu", "disk", "pc", "laptop", "computer", "the", "for", "and", "you", "pls", "plz",
    # "clock" is a real app; without this it gets "corrected" to "lock".
    "clock", "inprivate", "calculate", "compute", "evaluate",
    # Plurals must not be "corrected" into their singular command word ("windows"
    # -> "window" used to break "open windows settings" and "minimize all windows").
    "windows", "videos", "video", "apps", "tabs", "songs", "folders", "files",
}


def _fix_typos(text: str) -> str:
    if not text:
        return text
    if re.search(r"https?://|www\.|[\\/]|\\.[a-z0-9]{2,4}\\b", text.lower()):
        parts = text.split(" ", 1)
        head = parts[0].lower().strip()
        if head in _TYPO_MAP:
            parts[0] = _TYPO_MAP[head]
            return " ".join(parts)
        return text
    tokens = text.split()
    out = []
    for token in tokens:
        # Trailing punctuation ("windows?") must not look like a typo of a
        # command word just because the punctuation changes the similarity.
        core = token.strip(".,!?;:\"'()[]{}")
        lower = core.lower()
        if not lower:
            out.append(token)
            continue
        if lower in _SKIP_TYPO or len(lower) < 3 or any(ch.isdigit() for ch in lower):
            out.append(token)
            continue
        if lower in _TYPO_MAP:
            out.append(_TYPO_MAP[lower])
            continue
        if lower in _COMMAND_VOCAB:
            out.append(token)
            continue
        # Only correct near-miss command words; never rewrite normal English.
        match = difflib.get_close_matches(lower, _COMMAND_VOCAB, n=1, cutoff=0.84)
        if match:
            cand = match[0]
            ratio = difflib.SequenceMatcher(None, lower, cand).ratio()
            min_ratio = 0.9 if len(lower) <= 4 else 0.84
            if ratio >= min_ratio:
                out.append(cand)
            else:
                out.append(token)
        else:
            out.append(token)
    fixed = " ".join(out)
    fixed = re.sub(r"^reminder\s+me\b", "remind me", fixed, flags=re.IGNORECASE)
    return fixed

def _intent(name: str, args: dict[str, Any] | None = None, raw: str = "", conf: float = 0.95,
            kind: str = "action") -> Intent:
    return Intent(name=name, args=args or {}, raw=raw, confidence=conf, kind=kind)


def _parse_level(value: str) -> int | None:
    value = value.strip().lower()
    words = {
        "zero": 0, "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
        "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
        "max": 100, "maximum": 100, "full": 100, "half": 50, "min": 0, "minimum": 0,
        "low": 20, "high": 80, "mute": 0, "muted": 0, "silent": 0,
    }
    if value.isdigit():
        return max(0, min(100, int(value)))
    return words.get(value)


def _parse_create_folder(text: str) -> dict[str, str] | None:
    """Parse "create a folder on desktop called test" into name/location."""
    match = _CREATE_FOLDER_RE.match(text)
    if not match:
        return None
    rest = match.group(1).strip(" ,.")
    name = ""
    location = ""
    called = re.search(r"\b(?:called|named|name[ds]?)\s+(.+)$", rest, re.IGNORECASE)
    if called:
        tail = called.group(1).strip(" ,.")
        loc = re.search(
            r"\s+(?:on|in|inside|at)\s+(?:the\s+|my\s+)?(.+)$", tail, re.IGNORECASE
        )
        if loc:
            name = tail[: loc.start()].strip(" ,.")
            location = loc.group(1).strip(" ,.")
        else:
            name = tail
    else:
        loc = re.search(
            r"\s+(?:on|in|inside|at)\s+(?:the\s+|my\s+)?(.+)$", rest, re.IGNORECASE
        )
        if loc:
            name = rest[: loc.start()].strip(" ,.")
            location = loc.group(1).strip(" ,.")
        else:
            name = rest
    return {"name": name, "location": location}


_PLAY_COMMAND_RE = re.compile(
    r"^(?:play|put on|start playing)\s+.+|.+\s+play(?:\s+(?:it|this|that))?\s+(?:on|in)\s+.+"
)
_SMALLTALK_RE = re.compile(
    r"^(?:hi|hii+|hello+|hey+|yo+|sup|helo+|hlo|namaste|"
    r"what'?s up|whats up|wassup|wazzup|how are (?:you|u)|how r (?:you|u)|how do you do|"
    r"how(?:'?s| is) it going|how are you doing|who are you|what are you|what do you do|what all can you do|"
    r"what do u do|how do you feel|how r u feeling|how are u feeling|"
    r"tell me (?:a )?joke|say something|talk to me|let'?s chat|lets chat|can we talk|lets talk|"
    r"good (?:morning|afternoon|evening|night)|thank you|thanku|thnks|"
    r"ok+|okay+|cool|nice|great|awesome|hmm+|"
    r"i am (?:fine|good|ok|okay|great|sad|happy|tired|bored|confused)|im (?:fine|good|ok|okay|great|sad|happy|tired|bored|confused)|"
    r"i feel (?:sad|happy|tired|bored|confused|good|great|bad)|"
    r"who r u|what r u|are you there|you there)\b"
)

def _looks_like_question(text: str, raw: str = "") -> bool:
    # Clear commands should never be treated as questions.
    if _PLAY_COMMAND_RE.match(text):
        return False
    if raw.strip().endswith("?") or _QUESTION.match(text):
        # Smalltalk should stay conversational, not web-search.
        if _SMALLTALK_RE.match(text):
            return False
        return True
    # Informational queries without a question mark.
    return bool(
        re.search(r"\b(?:latest|news|price|cost|meaning|definition|review|vs|versus|"
                  r"how much|how many|score|who won|stock price|best|top \d|top ten|"
                  r"cheapest|recommend|near me|how to|how do i|how can i|ways to|tutorial)\b", text)
    )


def _command_like(text: str) -> bool:
    """True when a '?' sentence is really a command ("Can you open Chrome?")."""
    if (
        _CANCEL_SHUTDOWN_RE.match(text)
        or _SHUTDOWN_RE.match(text)
        or _RESTART_RE.match(text)
        or _SLEEP_RE.match(text)
        or _LOCK_RE.match(text)
        or _LOGOFF_RE.match(text)
        or _RECYCLE_RE.match(text)
        or _SCREENSHOT_RE.match(text)
        or _GOOGLE_RE.match(text)
        or _YOUTUBE_RE.match(text)
        or _OPEN_YT_RE.match(text)
        or _SPOTIFY_RE.match(text)
        or _OPEN_SEARCH_RE.match(text)
        or _OPEN_IN_BROWSER_RE.match(text)
        or _OPEN_IN_BROWSER_SEARCH_RE.match(text)
        or _OPEN_IN_BROWSER_PLAY_RE.match(text)
        or _OPEN_AND_SEARCH_RE.match(text)
        or _OPEN_AND_PLAY_RE.match(text)
        or _SEARCH_RE.match(text)
        or _SEARCH_ON_GOOGLE_RE.match(text)
        or _SEARCH_INTERNET_RE.match(text)
        or _FIND_APP_RE.match(text)
        or _UNINSTALL_RE.match(text)
        or _DELETE_TRACKED_RE.match(text)
        or _DO_THAT_RE.match(text)
        or _LIST_FOLDER_RE.match(text)
        or _TIMER_CANCEL_RE.match(text)
        or _NOTE_ADD_EMPTY_RE.match(text)
        or _BROWSER_BACK_RE.match(text)
        or _BROWSER_FORWARD_RE.match(text)
        or _NEXT_TAB_RE.match(text)
        or _PREV_TAB_RE.match(text)
        or _REFRESH_PAGE_RE.match(text)
        or _REOPEN_TAB_RE.match(text)
        or _BOOKMARK_PAGE_RE.match(text)
        or _FIND_ON_PAGE_RE.match(text)
        or _ZOOM_IN_RE.match(text)
        or _ZOOM_OUT_RE.match(text)
        or _ZOOM_RESET_RE.match(text)
        or _MEDIA_BARE_PLAY_RE.match(text)
        or _UNSUPPORTED_PHOTO_RE.match(text)
        or _UNSUPPORTED_ORDER_RE.match(text)
        or _FIND_FILE_BARE_RE.match(text)
        or _VOLUME_SET_RE.match(text)
        or _VOLUME_ALT_RE.match(text)
        or _VOLUME_DELTA_RE.match(text)
        or _VOLUME_TOGGLE_RE.match(text)
        or _VOLUME_UP_RE.match(text)
        or _VOLUME_DOWN_RE.match(text)
        or _VOLUME_MUTE_RE.match(text)
        or _VOLUME_UNMUTE_RE.match(text)
        or _VOLUME_QUERY_RE.match(text)
        or _BRIGHT_SET_RE.match(text)
        or _BRIGHT_ALT_RE.match(text)
        or _BRIGHT_UP_RE.match(text)
        or _BRIGHT_DOWN_RE.match(text)
        or _BRIGHT_QUERY_RE.match(text)
        or _BRIGHT_DELTA_RE.match(text)
        or _MEDIA_STOP_RE.match(text)
        or _PLAY_PRONOUN_RE.match(text)
        or _REPEAT_RE.match(text)
        or _MEDIA_NEXT_RE.match(text)
        or _MEDIA_PREV_RE.match(text)
        or _MUSIC_RE.match(text)
        or _MEDIA_PLAY_RE.match(text)
        or _SHOW_DESKTOP_RE.match(text)
        or _NEW_TAB_RE.match(text)
        or _CLOSE_TAB_RE.match(text)
        or _PRIVATE_RE.match(text)
        or _WIFI_RE.match(text)
        or _BLUETOOTH_RE.match(text)
        or _CLIP_READ_RE.match(text)
        or _CLIP_SUM_RE.match(text)
        or _CLIP_FIX_RE.match(text)
        or _CLIP_CLEAR_RE.match(text)
        or _NOTES_LIST_RE.match(text)
        or _REMINDERS_LIST_RE.match(text)
        or _CREATE_FOLDER_RE.match(text)
        or _ALARM_RE.match(text)
        or _FIND_FILE_RE.match(text)
        or _FIND_FILE_ALT_RE.match(text)
        or _UNSUPPORTED_MESSAGE_RE.match(text)
        or _UNSUPPORTED_DESTRUCTIVE_RE.match(text)
        or _UNSUPPORTED_CALENDAR_RE.match(text)
        or _UNSUPPORTED_PRINT_RE.match(text)
        or _UNSUPPORTED_SCAN_RE.match(text)
        or _UNSUPPORTED_RECORD_RE.match(text)
        or _DISPLAY_MODE_RE.match(text)
        or _POWER_DELAY_RE.match(text)
        or _SCREEN_OFF_RE.match(text)
        or _BATTERY_RE.match(text)
        or _NETWORK_STATUS_RE.match(text)
        or _TEMPERATURE_RE.match(text)
        or _LAST_DOWNLOAD_RE.match(text)
        or _SEARCH_FILES_RE.match(text)
        or _CLOSE_WINDOW_RE.match(text)
        or _MINIMIZE_WINDOW_RE.match(text)
        or _MAXIMIZE_WINDOW_RE.match(text)
        or _NEXT_WINDOW_RE.match(text)
        or _PREV_WINDOW_RE.match(text)
        or _TASK_VIEW_RE.match(text)
        or (_COPY_FILE_RE.match(text) and _FILE_EXT_RE.search(_COPY_FILE_RE.match(text).group(1)))
        or (_MOVE_FILE_RE.match(text) and _FILE_EXT_RE.search(_MOVE_FILE_RE.match(text).group(1)))
        or (_RENAME_FILE_RE.match(text) and _FILE_EXT_RE.search(_RENAME_FILE_RE.match(text).group(1)))
    ):
        return True
    if _CLEAN_RE.search(text):
        return True

    # "show me reddit" is an open command, but only when the target really is a
    # known website, web app, or obvious local folder. "show me the weather" stays a question.
    show_me = _SHOW_ME_RE.match(text)
    if show_me:
        target = show_me.group(1).strip()
        if target in {"weather", "temperature"}:
            return False
        if resolve_web_target(target) or web_app_url(target):
            return True
        if re.search(r"\b(?:folder|directory|downloads|documents|pictures|photos|videos|desktop|music|files)\b", target):
            return True

    # "where is budget.xlsx"
    where_file = _FIND_FILE_WHERE_RE.match(text)
    if where_file:
        return True

    close = _CLOSE_RE.match(text)
    if close:
        target = close.group(1).strip()
        if target and target not in {"me", "it", "this", "that"}:
            return True

    opened = _OPEN_RE.match(text)
    if opened:
        target = opened.group(1).strip()
        words = target.split()
        if (
            target
            and 0 < len(words) <= 6
            and words[0] not in {"me", "how", "what", "why", "who", "when", "where"}
        ):
            return True
    return False


_EXTRA_CONTEXT = {
    "this page",
    "that page",
    "the page",
    "the same page",
    "same page",
    "current page",
    "this tab",
    "that tab",
    "current tab",
    "this website",
    "that website",
    "current website",
    "this site",
    "that site",
}


def _is_context_target(value: str) -> bool:
    cleaned = re.sub(r"\s+", " ", (value or "").strip().lower())
    return cleaned in _CONTEXT_SITES or cleaned in _EXTRA_CONTEXT


def _context_target(
    context_site: str | None, context_url: str | None
) -> tuple[str, str, str] | None:
    if context_url:
        return context_url, (context_site or ""), ""
    if context_site:
        return site_page_target(context_site, "")
    return None


def _parse_raw_file_op(raw: str) -> tuple[str, dict[str, str]] | None:
    """Parse copy/move/rename with raw text so Windows backslashes survive."""
    match = re.match(
        r"^(copy|move|rename)\s+(?:the\s+)?(?:file\s+)?(.+?)\s+to\s+(.+)$",
        raw,
        re.IGNORECASE,
    )
    if not match:
        return None
    verb = match.group(1).lower()
    source = match.group(2).strip().strip("\"'")
    destination = match.group(3).strip().strip("\"'")
    if not re.match(r"^(?:[A-Za-z]:[\\/]|\\\\)", source):
        return None
    if verb == "rename":
        new_name = re.split(r"[\\/]", destination)[-1].strip()
        if not new_name:
            return None
        return ("rename_file", {"source": source, "new_name": new_name})
    return (
        "copy_file" if verb == "copy" else "move_file",
        {"source": source, "destination": destination},
    )


_SELF_LEARN_RE = re.compile(
    r"^(?:please\s+)?(?:learn|train|teach)"
    r"(?:\s+(?:yourself|your\s+model|your\s+brain|your\s+memory)"
    r"(?:\s+(?:from|on|using)\s+(?:your\s+)?"
    r"(?:mistakes?|tests?|experience|failures?))?"
    r"|\s+from\s+(?:your\s+)?(?:mistakes?|tests?|experience|failures?))$"
    r"|^(?:please\s+)?(?:run|start|do)\s+(?:your\s+)?"
    r"(?:self[-\s]?)?(?:tests?|training|learning)(?:\s+cycle)?$"
    r"|^(?:self[-\s]?learn|improve\s+yourself)$"
)
_LEARNING_STATUS_RE = re.compile(
    r"^(?:what|which)\s+(?:have\s+you\s+|did\s+you\s+)?learn(?:ed)?"
    r"(?:\s+(?:so\s+far|today|recently))?$"
    r"|^(?:show|list)\s+(?:me\s+)?(?:what\s+you\s+learned|your\s+learning)$"
    r"|^(?:learning|training)\s+status$"
)


def route(text: str, context_site: str | None = None, context_url: str | None = None) -> Intent:
    raw = text.strip()
    n = normalize(raw)
    if not n:
        return _intent("chat", {"text": raw}, raw, 0.1, "chat")

    # A real filesystem path (C:\..., \\server\...) should open, never be
    # treated as a website.  Use the raw text because normalisation strips "\".
    path_open = re.match(
        r"^(?:open|launch|start|show)\s+(?:the\s+)?(?:file\s+)?(.+)$", raw, re.IGNORECASE
    )
    if path_open:
        candidate = path_open.group(1).strip().strip("\"'")
        if re.match(r"^(?:[A-Za-z]:[\\/]|\\\\)", candidate):
            return _intent("open_file", {"query": candidate}, raw, 0.97)

    raw_file_op = _parse_raw_file_op(raw)
    if raw_file_op is not None:
        name, args = raw_file_op
        return _intent(name, args, raw, 0.97)

    # PowerShell keeps its raw spelling: normalisation would destroy quotes and pipes.
    raw_ps = _RUN_POWERSHELL_RE.match(raw.strip())
    if raw_ps:
        command = next((group for group in raw_ps.groups() if group), "").strip().strip("`")
        if command:
            return _intent("powershell", {"command": command}, raw, 0.95)

    # Self-training controls must win over app matching ("run your tests").
    if _SELF_LEARN_RE.match(n):
        return _intent("self_learn", {}, raw, 0.97)
    if _LEARNING_STATUS_RE.match(n):
        return _intent("learning_status", {}, raw, 0.95, "query")

    # Basic conversation / smalltalk (works with or without an LLM).
    if _SMALLTALK_RE.match(n) and not _command_like(n):
        # Avoid hijacking real commands/questions that merely start with "how are you...".
        if len(n.split()) <= 8 or n in {"what can you do", "what do you do", "what can u do", "what do u do"}:
            return _intent("chat", {"text": raw}, raw, 0.9, "conversational")

    # -- questions about this machine --------------------------------------
    # Answer with real data or an honest limit, never a model guess.
    if _IP_QUERY_RE.match(n):
        return _intent("ip_address", raw=raw, conf=0.95)
    if _WIFI_PASSWORD_RE.match(n):
        return _intent("unsupported", {"kind": "wifi_password"}, raw, 0.95)
    if _PAGE_SUMMARY_RE.match(n):
        return _intent("unsupported", {"kind": "page_summary"}, raw, 0.92)
    if _TRANSLATE_RE.match(n):
        # Translation is a genuine language task, not a PC action.
        return _intent("chat", {"text": raw}, raw, 0.85, "conversational")
    if _BATTERY_RE.match(n):
        return _intent("battery_status", raw=raw, conf=0.95)
    if _NETWORK_STATUS_RE.match(n):
        return _intent("network_status", raw=raw, conf=0.94)
    if _SCREEN_OFF_RE.match(n):
        return _intent("screen_off", raw=raw, conf=0.92)
    if _TEMPERATURE_RE.match(n):
        return _intent("unsupported", {"kind": "temperature"}, raw, 0.92)
    if _PC_SPECS_RE.search(n):
        return _intent("pc_specs", raw=raw, conf=0.94)
    if _GAME_MODE_RE.search(n):
        return _intent("game_mode", raw=raw, conf=0.93)
    last_download = _LAST_DOWNLOAD_RE.match(n)
    if last_download:
        action = "open" if n.startswith("open") else "list"
        return _intent("latest_download", {"action": action}, raw, 0.92)
    find_app = _FIND_APP_RE.match(n)
    if find_app:
        query = next((group for group in find_app.groups() if group), "").strip(" ,.")
        if query:
            return _intent("find_app", {"name": query}, raw, 0.94)

    file_search = _SEARCH_FILES_RE.match(n)
    if file_search:
        query = next((group for group in file_search.groups() if group), "").strip(" ,.")
        if query:
            return _intent("find_file", {"query": query}, raw, 0.92)

    folder_list = _LIST_FOLDER_RE.match(n)
    if folder_list:
        folder = next((group for group in folder_list.groups() if group), "").strip(" ,.")
        had_folder_word = bool(re.search(r"\b(?:folder|directory)\b", folder))
        folder = re.sub(r"\s+(?:folder|directory)$", "", folder).strip()
        is_path = bool(re.match(r"^(?:[a-z]:[\\/]|\\\\)", folder, re.IGNORECASE))
        if folder and (folder in FOLDERS or is_path or had_folder_word):
            return _intent("list_folder", {"folder": folder}, raw, 0.92)

    # -- window management -------------------------------------------------
    if _CLOSE_WINDOW_RE.match(n):
        return _intent("unsupported", {"kind": "close_window"}, raw, 0.9)
    if _MINIMIZE_WINDOW_RE.match(n):
        return _intent("minimize_window", raw=raw, conf=0.92)
    if _MAXIMIZE_WINDOW_RE.match(n):
        return _intent("maximize_window", raw=raw, conf=0.92)
    if _NEXT_WINDOW_RE.match(n):
        return _intent("switch_window", {"reverse": False}, raw, 0.92)
    if _PREV_WINDOW_RE.match(n):
        return _intent("switch_window", {"reverse": True}, raw, 0.92)
    if _TASK_VIEW_RE.match(n):
        return _intent("task_view", raw=raw, conf=0.92)

    # -- assistant control -------------------------------------------------
    if _STOP_RE.match(n):
        return _intent("stop", raw=raw, conf=1.0, kind="control")
    if _ASSISTANT_MUTE_RE.match(n):
        return _intent("assistant_mute", raw=raw, conf=0.98, kind="control")
    if _ASSISTANT_UNMUTE_RE.match(n):
        return _intent("assistant_unmute", raw=raw, conf=0.98, kind="control")
    if _HELP_RE.match(n):
        return _intent("help", raw=raw, conf=0.98)
    if _THANKS_RE.match(n):
        return _intent("thanks", raw=raw, conf=0.95, kind="chat")
    if _QUIT_RE.match(n):
        return _intent("quit", raw=raw, conf=1.0, kind="control")
    if _REPEAT_RE.match(n):
        return _intent("repeat", raw=raw, conf=0.9, kind="control")
    if _DO_THAT_RE.match(n):
        return _intent("do_last", raw=raw, conf=0.85, kind="control")

    # -- subtitles ---------------------------------------------------------
    if _SUBTITLE_INFO_RE.search(n):
        return _intent("subtitle_info", raw=raw, conf=0.92)
    retime = _SUBTITLE_RETIME_RE.search(n)
    if retime:
        value = next((group for group in retime.groups() if group), "0")
        try:
            offset = float(value)
        except ValueError:
            offset = 0.0
        return _intent("retime_subtitle", {"offset": offset}, raw, 0.9)
    subtitle = parse_subtitle_request(n)
    if subtitle is not None:
        return _intent("download_subtitle", subtitle, raw, 0.96)

    if _STARTUP_LIST_RE.match(n):
        return _intent("startup_list", raw=raw, conf=0.94)
    toggle = _STARTUP_TOGGLE_SUFFIX_RE.match(n) or _STARTUP_TOGGLE_PREFIX_RE.match(n)
    if toggle:
        name = toggle.group(2).strip()
        if name.casefold() not in {"apps", "app", "all", "them"}:
            enabled = toggle.group(1).startswith(("enable", "turn on"))
            return _intent("startup_toggle", {"name": name, "enabled": enabled}, raw, 0.93)
    if _END_HEAVY_RE.match(n):
        return _intent("end_heavy_apps", raw=raw, conf=0.92)

    # -- time / date -------------------------------------------------------
    if _TIME_RE.match(n):
        return _intent("time", raw=raw, conf=0.99)
    if _DATE_RE.match(n):
        return _intent("date", raw=raw, conf=0.99)

    # -- microphone health -------------------------------------------------
    if _MIC_RE.search(n):
        return _intent("mic_check", raw=raw, conf=0.95)

    # -- simple offline arithmetic -----------------------------------------
    expression = looks_like_math(n)
    if expression:
        return _intent("math", {"expression": expression}, raw, 0.95)

    # -- questions that map to a known command -----------------------------
    if _looks_like_question(n, raw):
        if _HEALTH_RE.search(n):
            return _intent("health", {"question": True}, raw, 0.9)
        weather = _WEATHER_RE.match(n)
        if weather:
            return _intent("weather", {"city": (weather.group(1) or "").strip()}, raw, 0.95)
        if re.search(r"\bweather\b|\btemperature\b", n):
            city_match = re.search(r"\b(?:in|at|for)\s+(.+)$", n)
            return _intent("weather", {"city": (city_match.group(1).strip() if city_match else "")}, raw, 0.9)
        if _TIME_RE.match(n) or n in {"show me the time", "show me time", "time please"}:
            return _intent("time", raw=raw, conf=0.95)
        if _DATE_RE.match(n) or n in {"show me the date", "show me date", "date please", "show me today"}:
            return _intent("date", raw=raw, conf=0.95)
        if _NOTES_LIST_RE.match(n):
            return _intent("note_list", raw=raw, conf=0.95)
        if _REMINDERS_LIST_RE.match(n):
            return _intent("reminder_list", raw=raw, conf=0.95)
        if _VOLUME_QUERY_RE.match(n):
            return _intent("volume_query", raw=raw, conf=0.95)
        if _BRIGHT_QUERY_RE.match(n):
            return _intent("brightness_query", raw=raw, conf=0.95)
        if _CLIP_READ_RE.match(n):
            return _intent("clipboard_read", raw=raw, conf=0.95)
        if _CLIP_SUM_RE.match(n):
            return _intent("clipboard_summarize", raw=raw, conf=0.95)
        # "Can you open Chrome?" / "google the best laptops?" are commands.
        if not _command_like(n):
            # Basic conversational questions should chat, not trigger web search.
            if _SMALLTALK_RE.match(n) or re.match(r"^(?:how are|how r|who are you|what are you|what do you do|what do u do|what can u do|what can you do|how do you feel|can we talk|tell me a joke|who r u|what r u)\b", n):
                return _intent("chat", {"text": raw}, raw, 0.85, "conversational")
            return _intent("ask", {"query": raw}, raw, 0.8, "query")

    # -- network settings --------------------------------------------------
    if _WIFI_RE.match(n):
        return _intent("open_app", {"name": "wifi"}, raw, 0.9)
    if _BLUETOOTH_RE.match(n):
        return _intent("open_app", {"name": "bluetooth"}, raw, 0.9)
    mode = _DISPLAY_MODE_RE.match(n)
    if mode:
        return _intent("open_app", {"name": mode.group("what")}, raw, 0.9)

    # -- power -------------------------------------------------------------
    if _CANCEL_SHUTDOWN_RE.match(n):
        return _intent("cancel_shutdown", raw=raw, conf=1.0, kind="control")
    delayed_power = _POWER_DELAY_RE.match(n)
    if delayed_power:
        seconds = parse_duration(delayed_power.group("delay"))
        if seconds:
            action = delayed_power.group("action")
            name = "restart" if ("restart" in action or "reboot" in action) else "shutdown"
            return _intent(name, {"seconds": int(seconds)}, raw, 0.98, "control")
    if _SHUTDOWN_RE.match(n):
        return _intent("shutdown", raw=raw, conf=0.98, kind="control")
    if _RESTART_RE.match(n):
        return _intent("restart", raw=raw, conf=0.98, kind="control")
    if _SLEEP_RE.match(n):
        return _intent("sleep", {"hibernate": n.startswith("hibernate")}, raw, 0.95, kind="control")
    if _LOCK_RE.match(n):
        return _intent("lock", raw=raw, conf=0.98, kind="control")
    if _LOGOFF_RE.match(n):
        return _intent("logoff", raw=raw, conf=0.95, kind="control")

    # -- maintenance -------------------------------------------------------
    if _RECYCLE_RE.match(n):
        return _intent("empty_recycle", raw=raw, conf=0.98, kind="control")
    # Uninstall before cleanup: "remove spotify from my computer" is an app
    # removal, not junk cleanup, even though it contains "remove" and "computer".
    uninstall = _UNINSTALL_RE.match(n)
    if uninstall:
        target = next((group for group in uninstall.groups() if group), "").strip(" ,.")
        target = re.sub(r"\s+(?:app|application|program|software)$", "", target).strip()
        if target in {"it", "this", "that"}:
            # "uninstall it" continues the app that was just found; a cleanup
            # verb continues the last scan instead.
            prefer = "app" if re.search(r"\buninstall\b", n) else "scan"
            return _intent("do_last", {"prefer": prefer}, raw, 0.9, kind="control")
        if (
            target
            and target not in {"it", "this", "that", "them", "these", "those"}
            and not re.search(
                r"\b(?:junk|temp|temporary|cache|files?|space|storage|disk|garbage|clutter)\b",
                target,
            )
        ):
            return _intent("uninstall_app", {"name": target}, raw, 0.92)

    # Health first: "check my pc health" is a status check, not a cleanup scan.
    if _HEALTH_RE.search(n):
        return _intent("health", raw=raw, conf=0.9)
    if _CLEAN_RE.search(n):
        if _CLEAN_SCAN_RE.search(n):
            return _intent("clean_scan", raw=raw, conf=0.9)
        return _intent("clean", raw=raw, conf=0.92, kind="control")

    if _DELETE_TRACKED_RE.match(n):
        return _intent("delete_tracked", raw=raw, conf=0.95, kind="control")


    # -- unsupported actions (answer honestly, never fake success) ---------
    alert = _TELEGRAM_ALERT_RE.match(raw)
    if alert:
        payload = next((g for g in alert.groups() if g and g.strip()), "").strip()
        return _intent(
            "telegram_alert",
            {"text": payload or "Notification from Jimmy"},
            raw,
            0.95,
        )
    if _UNSUPPORTED_CALENDAR_RE.match(n):
        return _intent("unsupported", {"kind": "calendar"}, raw, 0.9)
    if _UNSUPPORTED_PHOTO_RE.match(n):
        return _intent("unsupported", {"kind": "photo"}, raw, 0.9)
    if _UNSUPPORTED_ORDER_RE.match(n):
        return _intent("unsupported", {"kind": "order"}, raw, 0.9)
    if _UNSUPPORTED_DESTRUCTIVE_RE.match(n):
        return _intent("unsupported", {"kind": "delete"}, raw, 0.95)
    if _UNSUPPORTED_MESSAGE_RE.match(n):
        return _intent("unsupported", {"kind": "message"}, raw, 0.9)
    if _UNSUPPORTED_PRINT_RE.match(n):
        return _intent("unsupported", {"kind": "print"}, raw, 0.9)
    if _UNSUPPORTED_SCAN_RE.match(n):
        return _intent("unsupported", {"kind": "scan"}, raw, 0.9)
    if _UNSUPPORTED_RECORD_RE.match(n):
        return _intent("unsupported", {"kind": "record"}, raw, 0.9)

    # -- quick utilities ---------------------------------------------------
    if _SCREENSHOT_RE.match(n):
        return _intent("screenshot", raw=raw, conf=0.98)
    if _CLIP_SUM_RE.match(n):
        return _intent("clipboard_summarize", raw=raw, conf=0.95)
    if _CLIP_FIX_RE.match(n):
        return _intent("clipboard_fix", raw=raw, conf=0.95)
    if _CLIP_CLEAR_RE.match(n):
        return _intent("clipboard_clear", raw=raw, conf=0.95)
    if _CLIP_READ_RE.match(n):
        return _intent("clipboard_read", raw=raw, conf=0.95)
    copy_file = _COPY_FILE_RE.match(n)
    if copy_file and _FILE_EXT_RE.search(copy_file.group(1)):
        return _intent(
            "copy_file",
            {"source": copy_file.group(1).strip(), "destination": copy_file.group(2).strip()},
            raw,
            0.92,
        )
    move_file = _MOVE_FILE_RE.match(n)
    if move_file and _FILE_EXT_RE.search(move_file.group(1)):
        return _intent(
            "move_file",
            {"source": move_file.group(1).strip(), "destination": move_file.group(2).strip()},
            raw,
            0.92,
        )
    rename_file = _RENAME_FILE_RE.match(n)
    if rename_file and _FILE_EXT_RE.search(rename_file.group(1)):
        return _intent(
            "rename_file",
            {"source": rename_file.group(1).strip(), "new_name": rename_file.group(2).strip()},
            raw,
            0.92,
        )
    copy_match = _CLIP_COPY_RE.match(raw)
    if copy_match:
        return _intent("clipboard_copy", {"text": copy_match.group(1).strip()}, raw, 0.9)

    # -- notes / reminders -------------------------------------------------
    if _NOTES_CLEAR_RE.match(n):
        return _intent("note_clear", raw=raw, conf=0.95, kind="control")
    if _NOTES_LIST_RE.match(n):
        return _intent("note_list", raw=raw, conf=0.95)
    note = _NOTE_ADD_RE.match(n)
    if note:
        return _intent("note_add", {"text": note.group(1).strip()}, raw, 0.95)
    if _NOTE_ADD_EMPTY_RE.match(n):
        return _intent("note_add", {"text": ""}, raw, 0.9)
    remembered = _REMEMBER_RE.match(n)
    if remembered:
        body = remembered.group(1).strip()
        # "remember to call mom at 6" is a reminder; "remember my locker code" is a note.
        if n.startswith("remember to "):
            from .timeparse import parse_reminder

            if parse_reminder(body)[1] is not None:
                return _intent("reminder_add", {"text": body}, raw, 0.9)
        return _intent("note_add", {"text": body}, raw, 0.92)

    if _REMINDERS_LIST_RE.match(n):
        return _intent("reminder_list", raw=raw, conf=0.95)
    reminder = _REMINDER_ADD_RE.match(n)
    if reminder:
        return _intent("reminder_add", {"text": reminder.group(1).strip(" ,.")}, raw, 0.95)

    alarm = _ALARM_RE.match(n)
    if alarm:
        rest = re.sub(r"^.*?\balarm\b\s*", "", n).strip(" ,.")
        return _intent("reminder_add", {"text": f"alarm {rest}".strip()}, raw, 0.9)

    folder = _parse_create_folder(n)
    if folder is not None:
        return _intent(
            "create_folder",
            {"name": folder["name"], "location": folder["location"]},
            raw,
            0.92,
        )

    timer_cancel = _TIMER_CANCEL_RE.match(n)
    if timer_cancel:
        what = (timer_cancel.group("what") or timer_cancel.group("what2") or "").lower()
        kind = "timer" if what.startswith("timer") else "alarm" if what.startswith("alarm") else "reminder"
        return _intent("timer_cancel", {"kind": kind}, raw, 0.95, "control")

    timer = _TIMER_RE.match(n)
    if timer:
        phrase = (timer.group(1) or timer.group(2) or "").strip()
        seconds = parse_duration(phrase)
        if seconds:
            return _intent("timer_set", {"seconds": seconds}, raw, 0.95)
        return _intent("timer_set", {"seconds": 0, "phrase": phrase}, raw, 0.6)

    # -- volume / brightness / media --------------------------------------
    volume = _VOLUME_SET_RE.match(n) or _VOLUME_ALT_RE.match(n)
    if volume:
        level = _parse_level(volume.group(1))
        if level is not None:
            return _intent("volume_set", {"level": level}, raw, 0.98)
    volume_delta = _VOLUME_DELTA_RE.match(n)
    if volume_delta:
        delta = int(volume_delta.group(1))
        if re.match(r"^(?:decrease|lower|turn\s+down|reduce)", n):
            delta = -delta
        return _intent("volume_change", {"delta": delta}, raw, 0.95)
    if _VOLUME_TOGGLE_RE.match(n):
        return _intent("volume_toggle", raw=raw, conf=0.95)
    if _VOLUME_UP_RE.match(n):
        return _intent("volume_up", raw=raw, conf=0.98)
    if _VOLUME_DOWN_RE.match(n):
        return _intent("volume_down", raw=raw, conf=0.98)
    if _VOLUME_MUTE_RE.match(n):
        return _intent("volume_mute", raw=raw, conf=0.98)
    if _VOLUME_UNMUTE_RE.match(n):
        return _intent("volume_unmute", raw=raw, conf=0.98)
    if _VOLUME_QUERY_RE.match(n):
        return _intent("volume_query", raw=raw, conf=0.95)

    bright = _BRIGHT_SET_RE.match(n) or _BRIGHT_ALT_RE.match(n)
    if bright:
        level = _parse_level(bright.group(1))
        if level is not None:
            return _intent("brightness_set", {"level": level}, raw, 0.98)
    bright_delta = _BRIGHT_DELTA_RE.match(n)
    if bright_delta:
        delta = int(bright_delta.group(1))
        if re.match(r"^(?:decrease|lower|turn\s+down|reduce)", n):
            delta = -delta
        return _intent("brightness_change", {"delta": delta}, raw, 0.95)
    if _BRIGHT_UP_RE.match(n):
        return _intent("brightness_up", raw=raw, conf=0.98)
    if _BRIGHT_DOWN_RE.match(n):
        return _intent("brightness_down", raw=raw, conf=0.98)
    if _BRIGHT_QUERY_RE.match(n):
        return _intent("brightness_query", raw=raw, conf=0.95)

    if _MEDIA_STOP_RE.match(n):
        return _intent("media_stop", raw=raw, conf=0.98)
    if _MEDIA_NEXT_RE.match(n):
        return _intent("media_next", raw=raw, conf=0.95)
    if _MEDIA_PREV_RE.match(n):
        return _intent("media_prev", raw=raw, conf=0.95)
    if _MEDIA_BARE_PLAY_RE.match(n):
        return _intent("media_playpause", raw=raw, conf=0.9)
    if _MUSIC_RE.match(n):
        return _intent("music", raw=raw, conf=0.92)
    if _PLAY_PRONOUN_RE.match(n):
        return _intent("media_playpause", raw=raw, conf=0.9)
    if _MEDIA_PLAY_RE.match(n):
        return _intent("media_playpause", raw=raw, conf=0.95)

    if _SHOW_DESKTOP_RE.match(n):
        return _intent("show_desktop", raw=raw, conf=0.98)
    if _NEW_TAB_RE.match(n):
        return _intent("new_tab", raw=raw, conf=0.95)
    if _CLOSE_TAB_RE.match(n):
        return _intent("close_tab", raw=raw, conf=0.95)
    browser_actions = (
        (_BROWSER_BACK_RE, "back"),
        (_BROWSER_FORWARD_RE, "forward"),
        (_NEXT_TAB_RE, "next_tab"),
        (_PREV_TAB_RE, "prev_tab"),
        (_REFRESH_PAGE_RE, "refresh"),
        (_REOPEN_TAB_RE, "reopen_tab"),
        (_BOOKMARK_PAGE_RE, "bookmark"),
        (_FIND_ON_PAGE_RE, "find"),
        (_ZOOM_IN_RE, "zoom_in"),
        (_ZOOM_OUT_RE, "zoom_out"),
        (_ZOOM_RESET_RE, "zoom_reset"),
    )
    for pattern, action in browser_actions:
        if pattern.match(n):
            return _intent("browser_shortcut", {"action": action}, raw, 0.93)
    if _PRIVATE_RE.match(n):
        return _intent("private_window", {}, raw, 0.95)

    # -- weather -----------------------------------------------------------
    weather = _WEATHER_RE.match(n)
    if weather:
        city = next((g for g in weather.groups() if g), "").strip()
        return _intent("weather", {"city": city}, raw, 0.95)

    # -- file search -------------------------------------------------------
    find_file = (
        _FIND_FILE_RE.match(n)
        or _FIND_FILE_ALT_RE.match(n)
        or _FIND_FILE_WHERE_RE.match(n)
        or _FIND_FILE_BARE_RE.match(n)
    )
    if find_file:
        query = next((g for g in find_file.groups() if g), "").strip()
        if query:
            return _intent("find_file", {"query": query}, raw, 0.9)

    # -- web / media searches ---------------------------------------------
    # "open youtube in chrome and search for lofi"
    browser_search = _OPEN_IN_BROWSER_SEARCH_RE.match(n)
    if browser_search:
        target, browser, query = (
            browser_search.group(1).strip(),
            browser_search.group(2).strip(),
            browser_search.group(3).strip(),
        )
        if re.fullmatch(_BROWSER_WORD, target):
            return _intent("google", {"query": query, "browser": browser}, raw, 0.95)
        found = site_search_url(target, query) or site_search_url("google", query)
        if found:
            url, site_label, page_label = found
            return _intent(
                "open_url",
                {"url": url, "browser": browser, "site": site_label, "page": page_label},
                raw,
                0.95,
            )

    # "open spotify in chrome and play lofi"
    browser_play = _OPEN_IN_BROWSER_PLAY_RE.match(n)
    if browser_play:
        target, browser, query = (
            browser_play.group(1).strip(),
            browser_play.group(2).strip(),
            browser_play.group(3).strip(),
        )
        found = (
            site_search_url(target, query)
            or site_search_url("youtube", query)
            or site_search_url("google", query)
        )
        if found:
            url, site_label, page_label = found
            return _intent(
                "open_url",
                {"url": url, "browser": browser, "site": site_label, "page": page_label},
                raw,
                0.95,
            )

    # "open spotify and play lofi"
    and_play = _OPEN_AND_PLAY_RE.match(n)
    if and_play:
        target, query = and_play.group(1).strip(), and_play.group(2).strip()
        if re.fullmatch(r"(?:youtube|yt|you tube)", target):
            return _intent("youtube", {"query": query, "autoplay": True}, raw, 0.94)
        if re.fullmatch(r"spotify", target):
            return _intent("spotify", {"query": query, "autoplay": True}, raw, 0.94)
        found = site_search_url(target, query) or site_search_url("youtube", query)
        if found:
            url, site_label, page_label = found
            if site_label == "youtube":
                return _intent("youtube", {"query": query, "autoplay": True}, raw, 0.93)
            return _intent(
                "open_url",
                {"url": url, "site": site_label, "page": page_label},
                raw,
                0.93,
            )

    # "open gmail and search for invoice" / "open youtube and search for ..."
    and_search = _OPEN_AND_SEARCH_RE.match(n)
    if and_search:
        target, query = and_search.group(1).strip(), and_search.group(2).strip()
        if re.fullmatch(_BROWSER_WORD, target):
            return _intent("google", {"query": query, "browser": target}, raw, 0.93)
        # If it says play on youtube/spotify, prefer direct play.
        if re.fullmatch(r"(?:youtube|yt|you tube)", target) and re.search(r"\bplay\b", n):
            return _intent("youtube", {"query": query, "autoplay": True}, raw, 0.94)
        if re.fullmatch(r"spotify", target) and re.search(r"\bplay\b", n):
            return _intent("spotify", {"query": query, "autoplay": True}, raw, 0.94)
        found = site_search_url(target, query) or site_search_url("google", query)
        if found:
            url, site_label, page_label = found
            return _intent(
                "open_url",
                {"url": url, "site": site_label, "page": page_label},
                raw,
                0.93,
            )

    # "open this page" / "open that site" with no browser named.
    if _CONTEXT_OPEN_RE.match(n):
        resolved = _context_target(context_site, context_url)
        if resolved:
            url, site_label, page_label = resolved
            return _intent(
                "open_url",
                {"url": url, "site": site_label, "page": page_label},
                raw,
                0.95,
            )
        return _intent("open_page", {"page": "this"}, raw, 0.7)

    # Explicit browser choice: "open youtube in chrome".
    in_browser = _OPEN_IN_BROWSER_RE.match(n)
    if in_browser:
        target, browser = in_browser.group(1).strip(), in_browser.group(2).strip()
        target_clean = re.sub(r"^(?:a|an|the)\s+", "", target)

        if target_clean in {"new tab", "new browser tab", "new window"}:
            return _intent("open_app", {"name": browser}, raw, 0.92)
        if re.match(r"^(?:incognito|private|inprivate)", target_clean):
            return _intent("private_window", {"browser": browser}, raw, 0.97)
        if _is_context_target(target):
            resolved = _context_target(context_site, context_url)
            if resolved:
                url, site_label, page_label = resolved
                return _intent(
                    "open_url",
                    {"url": url, "browser": browser, "site": site_label, "page": page_label},
                    raw,
                    0.95,
                )
            return _intent("open_page", {"page": "this"}, raw, 0.7)

        resolved = resolve_web_target(target)
        if not resolved:
            # "open history in chrome" / "open settings in edge".
            resolved = site_page_target(browser, target)
        if not resolved:
            web = web_app_url(target)
            if web:
                resolved = (web, target, target)
        if not resolved and target_clean in {
            "history",
            "downloads",
            "settings",
            "preferences",
            "extensions",
            "addons",
            "passwords",
            "logins",
            "bookmarks",
        }:
            # Firefox and friends have no addressable page URL; just open it.
            return _intent("open_app", {"name": browser}, raw, 0.9)
        if resolved:
            url, site, page = resolved
            return _intent(
                "open_url",
                {"url": url, "browser": browser, "site": site, "page": page},
                raw,
                0.95,
            )
        # The target is a real desktop app, not a website. Open the app itself
        # instead of passing "spotify in chrome" to the app resolver.
        return _intent("open_app", {"name": target}, raw, 0.85)

    # "open the login page in github" / "open the login page of github".
    page_in = _OPEN_PAGE_RE.match(n)
    if page_in:
        page, site = page_in.group(1).strip(), page_in.group(2).strip()
        if site in _CONTEXT_SITES:
            if page in {"the", "this", "that", "current"}:
                resolved = _context_target(context_site, context_url)
                if resolved:
                    url, site_label, page_label = resolved
                    return _intent(
                        "open_url",
                        {"url": url, "site": site_label, "page": page_label},
                        raw,
                        0.95,
                    )
            site = context_site or ""
        if site:
            resolved = resolve_web_target(f"{page} in {site}")
            if resolved:
                url, site_label, page_label = resolved
                return _intent(
                    "open_url",
                    {"url": url, "site": site_label, "page": page_label},
                    raw,
                    0.95,
                )
        return _intent("open_page", {"page": page}, raw, 0.8)

    # "in github open the login page" / "in this open the login page".
    in_site = _IN_SITE_OPEN_RE.match(n)
    if in_site:
        site, page = in_site.group(1).strip(), in_site.group(2).strip()
        if site in _CONTEXT_SITES:
            site = context_site or ""
        if site:
            resolved = site_page_target(site, page)
            if not resolved:
                resolved = resolve_web_target(f"{page} in {site}")
            if resolved:
                url, site_label, page_label = resolved
                return _intent(
                    "open_url",
                    {"url": url, "site": site_label, "page": page_label},
                    raw,
                    0.95,
                )
        return _intent("open_page", {"page": page}, raw, 0.8)

    # "open github login page" / "open the login page" (uses the last site).
    page_short = _OPEN_PAGE_SHORT_RE.match(n)
    if page_short:
        page = page_short.group(1).strip()
        resolved = resolve_web_target(page, context_site)
        if resolved:
            url, site_label, page_label = resolved
            return _intent(
                "open_url",
                {"url": url, "site": site_label, "page": page_label},
                raw,
                0.95,
            )
        return _intent("open_page", {"page": page}, raw, 0.8)

    spotify = _SPOTIFY_RE.match(n)
    if spotify:
        return _intent("spotify", {"query": spotify.group(1).strip(), "autoplay": True}, raw, 0.92)
    youtube = _YOUTUBE_RE.match(n) or _OPEN_YT_RE.match(n)
    if youtube:
        query = youtube.group(1).strip()
        # "open youtube studio" / "open history in youtube" are pages, not searches.
        if ("youtube", query) in SITE_PAGES:
            resolved = site_page_target("youtube", query)
            if resolved:
                url, site_label, page_label = resolved
                return _intent(
                    "open_url",
                    {"url": url, "site": site_label, "page": page_label},
                    raw,
                    0.95,
                )
        # "search ..." on youtube should still play when user asked to play.
        autoplay = bool(re.search(r"\b(?:play|put on|start playing|listen to)\b", n))
        return _intent("youtube", {"query": query, "autoplay": autoplay}, raw, 0.93)
    compound = _OPEN_SEARCH_RE.match(n)
    if compound:
        return _intent("google", {"query": compound.group(1).strip()}, raw, 0.95)
    google = _GOOGLE_RE.match(n)
    if google:
        return _intent("google", {"query": google.group(1).strip()}, raw, 0.95)
    on_google = _SEARCH_ON_GOOGLE_RE.match(n)
    if on_google:
        query = re.sub(r"^for\s+", "", on_google.group(1).strip())
        return _intent("google", {"query": query}, raw, 0.93)
    if _SEARCH_INTERNET_RE.match(n):
        return _intent("search_internet", raw=raw, conf=0.95)
    search = _SEARCH_RE.match(n)
    if search:
        return _intent("web_search", {"query": search.group(1).strip()}, raw, 0.9, "query")

    if re.search(r"\bplay\b", n):
        play = re.match(r"^(?:play|put on|start playing)\s+(.+)$", n)
        if play:
            query = play.group(1).strip()
            # "play ... on spotify"
            mspot = re.match(r"^(.+?)\s+(?:on|in)\s+spotify$", query)
            if mspot and mspot.group(1).strip():
                return _intent("spotify", {"query": mspot.group(1).strip(), "autoplay": True}, raw, 0.9)
            # "play ... on youtube/yt"
            myt = re.match(r"^(.+?)\s+(?:on|in)\s+(?:youtube|yt|you tube)$", query)
            if myt and myt.group(1).strip():
                return _intent("youtube", {"query": myt.group(1).strip(), "autoplay": True}, raw, 0.9)
            if query not in {"music", "video", "song", "media", "some music"}:
                # strip trailing "on yt/youtube" remnants
                q2 = re.sub(r"\s+(?:on|in)\s+(?:youtube|yt|you tube)$", "", query).strip()
                return _intent("youtube", {"query": q2 or query, "autoplay": True}, raw, 0.88)
        # "latest hindi song play on youtube" / "... play this on youtube"
        play_tail = re.match(r"^(.+?)\s+play(?:\s+(?:it|this|that))?\s+(?:on|in)\s+(?:youtube|yt|you tube)$", n)
        if play_tail and play_tail.group(1).strip():
            return _intent("youtube", {"query": play_tail.group(1).strip(), "autoplay": True}, raw, 0.86)
        play_tail_sp = re.match(r"^(.+?)\s+play(?:\s+(?:it|this|that))?\s+(?:on|in)\s+spotify$", n)
        if play_tail_sp and play_tail_sp.group(1).strip():
            return _intent("spotify", {"query": play_tail_sp.group(1).strip(), "autoplay": True}, raw, 0.86)

    # "open login in github" / "open settings in chrome" (page word omitted).
    open_in_site = _OPEN_X_IN_SITE_RE.match(n)
    if open_in_site:
        target, site = open_in_site.group(1).strip(), open_in_site.group(2).strip()
        if site in {"explorer", "file explorer", "files", "file manager"}:
            return _intent("open_app", {"name": target}, raw, 0.9)
        if site in _CONTEXT_SITES:
            site = context_site or ""
        if site:
            resolved = resolve_web_target(f"{target} in {site}")
            if not resolved:
                resolved = site_page_target(site, target)
            if resolved:
                url, site_label, page_label = resolved
                return _intent(
                    "open_url",
                    {"url": url, "site": site_label, "page": page_label},
                    raw,
                    0.92,
                )

    # -- apps --------------------------------------------------------------
    close = _CLOSE_RE.match(n)
    if close:
        target = close.group(1).strip()
        if target and target not in {"pc", "computer", "laptop", "system"}:
            return _intent("close_app", {"name": target}, raw, 0.9)

    focus = _FOCUS_RE.match(n)
    if focus:
        target = focus.group(1).strip()
        if target and target not in {"me", "you"}:
            return _intent("focus_app", {"name": target}, raw, 0.82)

    # "show me reddit" / "show me my downloads folder"
    show_me = _SHOW_ME_RE.match(n)
    if show_me:
        target = show_me.group(1).strip()
        if target in {"time", "the time", "current time"}:
            return _intent("time", raw=raw, conf=0.95)
        if target in {"date", "the date", "today", "todays date"}:
            return _intent("date", raw=raw, conf=0.95)
        if target not in {"weather", "temperature"}:
            resolved = resolve_web_target(target)
            if resolved:
                url, site_label, page_label = resolved
                return _intent(
                    "open_url",
                    {"url": url, "site": site_label, "page": page_label},
                    raw,
                    0.9,
                )
            if web_app_url(target):
                return _intent("open_app", {"name": target}, raw, 0.9)
            # Local folder / app-like targets.
            from .apps import AppCatalog as _AppCatalog

            cleaned = re.sub(r"^(?:my\s+|the\s+)+", "", target).strip()
            candidate = _AppCatalog().resolve(cleaned)
            if candidate.kind != "unknown":
                return _intent("open_app", {"name": cleaned}, raw, 0.88)
            if re.search(
                r"\b(?:folder|directory|downloads|documents|pictures|photos|videos|desktop|music|files)\b",
                target,
            ):
                return _intent("open_app", {"name": cleaned or target}, raw, 0.85)

    opened = _OPEN_RE.match(n)
    if opened:
        target = opened.group(1).strip()
        target = re.sub(r"\s+(?:app|application)$", "", target)
        target = re.sub(r"^(?:the\s+)?(?:file|document)\s+", "", target).strip()
        if target:
            if _FILE_EXT_RE.search(target) and not re.match(
                r"^(?:https?://|www\.)", target, re.IGNORECASE
            ):
                return _intent("open_file", {"query": target}, raw, 0.95)
            if _URL_RE.match(target):
                url = target
                if not re.match(r"^https?://", url, re.IGNORECASE):
                    url = "https://" + url
                return _intent("open_url", {"url": url}, raw, 0.95)
            resolved = resolve_web_target(target)
            if resolved and resolved[2] and resolved[2] != resolved[1]:
                url, site_label, page_label = resolved
                return _intent(
                    "open_url",
                    {"url": url, "site": site_label, "page": page_label},
                    raw,
                    0.93,
                )
            return _intent("open_app", {"name": target}, raw, 0.93)

    reverse = _REVERSE_OPEN_RE.match(n)
    if reverse:
        return _intent("open_app", {"name": reverse.group(1).strip()}, raw, 0.7)

    # -- conversation ------------------------------------------------------
    return _intent("chat", {"text": raw}, raw, 0.4, "chat")
