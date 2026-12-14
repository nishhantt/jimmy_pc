"""App, folder, settings-page, and website resolution for Windows."""
from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import subprocess
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path

import psutil
from rapidfuzz import fuzz, process

log = logging.getLogger(__name__)

_THIS_PC = os.environ.get("COMPUTERNAME", "")

PROTECTED_PROCESSES = {
    "system",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "winlogon.exe",
    "services.exe",
    "lsass.exe",
    "svchost.exe",
    "dwm.exe",
    "fontdrvhost.exe",
    "audiodg.exe",
    "msmpeng.exe",
    "securityhealthservice.exe",
    "sihost.exe",
    "taskhostw.exe",
    "ctfmon.exe",
    "explorer.exe",
    "searchhost.exe",
}


@dataclass
class AppTarget:
    kind: str  # exe | path | uri | url | unknown
    target: str
    display: str
    score: float = 1.0


# Apps that are only websites.
SITES: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "youtube music": "https://music.youtube.com",
    "yt music": "https://music.youtube.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
    "google maps": "https://maps.google.com",
    "maps": "https://maps.google.com",
    "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com",
    "google docs": "https://docs.google.com",
    "docs": "https://docs.google.com",
    "google sheets": "https://docs.google.com/spreadsheets",
    "sheets": "https://docs.google.com/spreadsheets",
    "google slides": "https://docs.google.com/presentation",
    "slides": "https://docs.google.com/presentation",
    "google calendar": "https://calendar.google.com",
    "calendar": "https://calendar.google.com",
    "google meet": "https://meet.google.com",
    "meet": "https://meet.google.com",
    "google photos": "https://photos.google.com",
    "google keep": "https://keep.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "chat gpt": "https://chatgpt.com",
    "openai": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "gemini": "https://gemini.google.com",
    "perplexity": "https://www.perplexity.ai",
    "whatsapp web": "https://web.whatsapp.com",
    "whatsapp": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com",
    "facebook": "https://www.facebook.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "reddit": "https://www.reddit.com",
    "netflix": "https://www.netflix.com",
    "prime video": "https://www.primevideo.com",
    "hotstar": "https://www.hotstar.com",
    "disney plus": "https://www.hotstar.com",
    "spotify web": "https://open.spotify.com",
    "spotify": "https://open.spotify.com",
    "linkedin": "https://www.linkedin.com",
    "stack overflow": "https://stackoverflow.com",
    "stackoverflow": "https://stackoverflow.com",
    "wikipedia": "https://www.wikipedia.org",
    "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com",
    "myntra": "https://www.myntra.com",
    "swiggy": "https://www.swiggy.com",
    "zomato": "https://www.zomato.com",
    "paytm": "https://paytm.com",
    "phonepe": "https://www.phonepe.com",
    "irctc": "https://www.irctc.co.in",
    "notion": "https://www.notion.so",
    "figma": "https://www.figma.com",
    "canva": "https://www.canva.com",
    "trello": "https://trello.com",
    "slack": "https://app.slack.com/client",
    "discord": "https://discord.com/app",
    "telegram web": "https://web.telegram.org",
    "news": "https://news.google.com",
    "weather": "https://www.google.com/search?q=weather",
}

# Common page names people ask Jimmy to open on a site.
PAGE_PATHS: dict[str, str] = {
    "login": "/login",
    "log in": "/login",
    "sign in": "/login",
    "signin": "/login",
    "signup": "/signup",
    "sign up": "/signup",
    "register": "/signup",
    "registration": "/signup",
    "settings": "/settings",
    "preferences": "/settings",
    "notifications": "/notifications",
    "messages": "/messages",
    "inbox": "/inbox",
    "dashboard": "/dashboard",
    "profile": "/profile",
    "help": "/help",
    "support": "/support",
    "pricing": "/pricing",
    "docs": "/docs",
    "home": "",
}

# Site-specific pages where the generic path would be wrong.
SITE_PAGES: dict[tuple[str, str], str] = {
    ("github", "pull requests"): "/pulls",
    ("github", "pulls"): "/pulls",
    ("github", "issues"): "/issues",
    ("github", "notifications"): "/notifications",
    ("github", "settings"): "/settings",
    ("github", "pages"): "https://pages.github.com",
    ("github", "actions"): "https://github.com/features/actions",
    ("github", "explore"): "https://github.com/explore",
    ("github", "trending"): "https://github.com/trending",
    ("gmail", "inbox"): "https://mail.google.com/mail/u/0/#inbox",
    ("gmail", "sent"): "https://mail.google.com/mail/u/0/#sent",
    ("gmail", "drafts"): "https://mail.google.com/mail/u/0/#drafts",
    ("gmail", "starred"): "https://mail.google.com/mail/u/0/#starred",
    ("gmail", "compose"): "https://mail.google.com/mail/u/0/#inbox?compose=new",
    ("youtube", "music"): "https://music.youtube.com",
    ("youtube", "studio"): "https://studio.youtube.com",
    ("youtube", "subscriptions"): "https://www.youtube.com/feed/subscriptions",
    ("youtube", "history"): "https://www.youtube.com/feed/history",
    ("youtube", "trending"): "https://www.youtube.com/feed/trending",
    ("youtube", "playlists"): "https://www.youtube.com/feed/playlists",
    ("youtube", "shorts"): "https://www.youtube.com/shorts",
    ("youtube", "watch later"): "https://www.youtube.com/playlist?list=WL",
    ("youtube", "liked videos"): "https://www.youtube.com/playlist?list=LL",
    ("google", "docs"): "https://docs.google.com",
    ("google", "drive"): "https://drive.google.com",
    ("google", "maps"): "https://maps.google.com",
    ("google", "mail"): "https://mail.google.com",
    ("google", "photos"): "https://photos.google.com",
    ("google", "sheets"): "https://docs.google.com/spreadsheets",
    ("google", "slides"): "https://docs.google.com/presentation",
    ("google", "calendar"): "https://calendar.google.com",
    ("google", "keep"): "https://keep.google.com",
    ("google", "meet"): "https://meet.google.com",
    ("chatgpt", "history"): "https://chatgpt.com/",
}

# Desktop apps that also have a web app. Used only when the user explicitly
# asks for a browser ("open spotify in chrome") or when the app is missing.
APP_WEB: dict[str, str] = {
    "spotify": "https://open.spotify.com",
    "whatsapp": "https://web.whatsapp.com",
    "telegram": "https://web.telegram.org",
    "discord": "https://discord.com/app",
    "slack": "https://app.slack.com/client",
    "teams": "https://teams.microsoft.com",
    "microsoft teams": "https://teams.microsoft.com",
    "zoom": "https://zoom.us",
    "outlook": "https://outlook.live.com/mail",
    "microsoft outlook": "https://outlook.live.com/mail",
    "email": "https://mail.google.com",
    "e-mail": "https://mail.google.com",
    "mail": "https://mail.google.com",
    "inbox": "https://mail.google.com",
    "gmail": "https://mail.google.com",
    "notion": "https://www.notion.so",
    "figma": "https://www.figma.com",
    "canva": "https://www.canva.com",
    "trello": "https://trello.com",
    "store": "https://apps.microsoft.com",
    "microsoft store": "https://apps.microsoft.com",
}


def web_app_url(name: str) -> str | None:
    """Return the web version of a desktop app, if one is known."""
    return APP_WEB.get(_clean_name(name))


def site_search_url(site: str, query: str) -> tuple[str, str, str] | None:
    """Resolve "search <query> on <site>" to that site's search URL."""
    resolved = site_lookup(site)
    if not resolved:
        return None
    _base, label = resolved
    from urllib.parse import quote, quote_plus

    encoded = quote_plus(query)
    overrides = {
        "youtube": f"https://www.youtube.com/results?search_query={encoded}",
        "google": f"https://www.google.com/search?q={encoded}",
        "gmail": f"https://mail.google.com/mail/u/0/#search/{quote(query)}",
        "github": f"https://github.com/search?q={encoded}",
        "reddit": f"https://www.reddit.com/search/?q={encoded}",
        "amazon": f"https://www.amazon.in/s?k={encoded}",
        "flipkart": f"https://www.flipkart.com/search?q={encoded}",
        "spotify web": f"https://open.spotify.com/search/{quote(query)}",
        "spotify": f"https://open.spotify.com/search/{quote(query)}",
        "twitter": f"https://x.com/search?q={encoded}",
    }
    url = overrides.get(label)
    if not url:
        return None
    return url, label, f"search for {query}"

BROWSER_EXES: dict[str, str] = {
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "firefox": "firefox.exe",
    "brave": "brave.exe",
    "brave browser": "brave.exe",
    "opera": "opera.exe",
    "opera gx": "opera.exe",
}

FOLDERS: dict[str, str] = {
    "downloads": str(Path.home() / "Downloads"),
    "documents": str(Path.home() / "Documents"),
    "pictures": str(Path.home() / "Pictures"),
    "photos": str(Path.home() / "Pictures"),
    "music": str(Path.home() / "Music"),
    "songs": str(Path.home() / "Music"),
    "videos": str(Path.home() / "Videos"),
    "video": str(Path.home() / "Videos"),
    "desktop": str(Path.home() / "Desktop"),
    "screenshot": str(Path.home() / "Pictures" / "Jimmy"),
    "screenshots": str(Path.home() / "Pictures" / "Jimmy"),
    "screen shots": str(Path.home() / "Pictures" / "Jimmy"),
    "home": str(Path.home()),
    "user folder": str(Path.home()),
    "temp folder": os.environ.get("TEMP", ""),
    "recent files": os.path.join(
        os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Recent"
    ),
    "recent items": os.path.join(
        os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Recent"
    ),
    "recent documents": os.path.join(
        os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Recent"
    ),
    "recycle bin": "shell:RecycleBinFolder",
    "trash": "shell:RecycleBinFolder",
    "this pc": "shell:MyComputerFolder",
    "my computer": "shell:MyComputerFolder",
    "control panel": "shell:ControlPanelFolder",
    "startup folder": os.path.join(
        os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "Startup"
    ),
}

SETTINGS: dict[str, str] = {
    "settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "system settings": "ms-settings:",
    "wifi": "ms-settings:network-wifi",
    "wi fi": "ms-settings:network-wifi",
    "wlan": "ms-settings:network-wifi",
    "wifi settings": "ms-settings:network-wifi",
    "wi fi settings": "ms-settings:network-wifi",
    "network settings": "ms-settings:network",
    "ethernet settings": "ms-settings:network-ethernet",
    "vpn settings": "ms-settings:network-vpn",
    "proxy settings": "ms-settings:network-proxy",
    "airplane mode": "ms-settings:network-airplanemode",
    "mobile hotspot": "ms-settings:network-mobilehotspot",
    "bluetooth": "ms-settings:bluetooth",
    "bluetooth settings": "ms-settings:bluetooth",
    "display": "ms-settings:display",
    "display settings": "ms-settings:display",
    "screen settings": "ms-settings:display",
    "night light": "ms-settings:nightlight",
    "dark mode": "ms-settings:personalization",
    "sound": "ms-settings:sound",
    "sound settings": "ms-settings:sound",
    "audio settings": "ms-settings:sound",
    "microphone": "ms-settings:privacy-microphone",
    "microphone settings": "ms-settings:privacy-microphone",
    "camera settings": "ms-settings:privacy-webcam",
    "webcam settings": "ms-settings:privacy-webcam",
    "updates": "ms-settings:windowsupdate",
    "windows update": "ms-settings:windowsupdate",
    "update settings": "ms-settings:windowsupdate",
    "apps": "ms-settings:appsfeatures",
    "apps settings": "ms-settings:appsfeatures",
    "installed apps": "ms-settings:appsfeatures",
    "storage": "ms-settings:storagesense",
    "storage settings": "ms-settings:storagesense",
    "power": "ms-settings:powersleep",
    "power settings": "ms-settings:powersleep",
    "battery settings": "ms-settings:batterysaver",
    "accounts": "ms-settings:yourinfo",
    "account settings": "ms-settings:yourinfo",
    "date and time": "ms-settings:dateandtime",
    "date and time settings": "ms-settings:dateandtime",
    "time settings": "ms-settings:dateandtime",
    "language settings": "ms-settings:regionlanguage",
    "region settings": "ms-settings:regionformatting",
    "network": "ms-settings:network",
    "privacy": "ms-settings:privacy",
    "privacy settings": "ms-settings:privacy",
    "default apps": "ms-settings:defaultapps",
    "startup apps": "ms-settings:startupapps",
    "startup": "ms-settings:startupapps",
    "about": "ms-settings:about",
    "about settings": "ms-settings:about",
    "recovery": "ms-settings:recovery",
    "recovery settings": "ms-settings:recovery",
    "accessibility": "ms-settings:easeofaccess",
    "accessibility settings": "ms-settings:easeofaccess",
    "notifications": "ms-settings:notifications",
    "notification settings": "ms-settings:notifications",
    "taskbar settings": "ms-settings:taskbar",
    "mouse settings": "ms-settings:mousetouchpad",
    "touchpad settings": "ms-settings:mousetouchpad",
    "keyboard settings": "ms-settings:keyboard",
    "typing settings": "ms-settings:typing",
    "personalization": "ms-settings:personalization",
    "personalization settings": "ms-settings:personalization",
    "background settings": "ms-settings:personalization-background",
    "lock screen settings": "ms-settings:lockscreen",
    "themes": "ms-settings:themes",
    "fonts": "ms-settings:fonts",
    "troubleshoot": "ms-settings:troubleshoot",
    "activation": "ms-settings:activation",
    "optional features": "ms-settings:optionalfeatures",
    "multitasking": "ms-settings:multitasking",
    "gaming settings": "ms-settings:gaming-gamebar",
}

EXE_ALIASES: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "command prompt": "cmd.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "pwsh": "pwsh.exe",
    "file explorer": "explorer.exe",
    "files": "explorer.exe",
    "explorer": "explorer.exe",
    "task manager": "taskmgr.exe",
    "taskmgr": "taskmgr.exe",
    "registry editor": "regedit.exe",
    "regedit": "regedit.exe",
    "snipping tool": "snippingtool.exe",
    "snip": "snippingtool.exe",
    "magnifier": "magnify.exe",
    "on screen keyboard": "osk.exe",
    "keyboard": "osk.exe",
    "character map": "charmap.exe",
    "windows terminal": "wt.exe",
    "terminal": "wt.exe",
    "device manager": "devmgmt.msc",
    "disk cleanup": "cleanmgr.exe",
    "event viewer": "eventvwr.msc",
    "services": "services.msc",
    "system information": "msinfo32.exe",
    "system info": "msinfo32.exe",
    "resource monitor": "resmon.exe",
    "media player": "wmplayer.exe",
    "windows media player": "wmplayer.exe",
    "remote desktop": "mstsc.exe",
    "wordpad": "write.exe",
    "photos": "ms-photos:",
    "camera": "microsoft.windows.camera:",
    "webcam": "microsoft.windows.camera:",
    "clock": "ms-clock:",
    "alarms": "ms-clock:",
    "store": "ms-windows-store:",
    "microsoft store": "ms-windows-store:",
    "xbox": "ms-gamingoverlay:",
    "game bar": "ms-gamingoverlay:",
}

NAME_HINTS: dict[str, str] = {
    "code": "visual studio code",
    "vs code": "visual studio code",
    "vscode": "visual studio code",
    "vs": "visual studio",
    "word": "microsoft word",
    "excel": "microsoft excel",
    "powerpoint": "microsoft powerpoint",
    "ppt": "microsoft powerpoint",
    "outlook": "microsoft outlook",
    "email": "gmail",
    "e-mail": "gmail",
    "mail": "gmail",
    "inbox": "gmail",    "onenote": "microsoft onenote",
    "edge": "microsoft edge",
    "teams": "microsoft teams",
    "chrome": "google chrome",
    "browser": "google chrome",
    "default browser": "google chrome",
    "internet": "google chrome",
    "web": "google chrome",
    "brave": "brave browser",
    "whatsapp": "whatsapp",
    "telegram": "telegram desktop",
    "vlc": "vlc media player",
    "obs": "obs studio",
    "steam": "steam",
    "discord": "discord",
    "slack": "slack",
    "zoom": "zoom workplace",
    "spotify": "spotify",
    "photoshop": "adobe photoshop",
    "illustrator": "adobe illustrator",
    "premiere": "adobe premiere pro",
    "after effects": "adobe after effects",
    "blender": "blender",
    "unity": "unity hub",
    "android studio": "android studio",
    "intellij": "intellij idea",
    "pycharm": "pycharm",
    "postman": "postman",
    "git bash": "git bash",
    "notepad plus plus": "notepad++",
    "notepad++": "notepad++",
}

PROCESS_HINTS: dict[str, tuple[str, ...]] = {
    "google chrome": ("chrome.exe",),
    "chrome": ("chrome.exe",),
    "microsoft edge": ("msedge.exe",),
    "edge": ("msedge.exe",),
    "firefox": ("firefox.exe",),
    "brave browser": ("brave.exe",),
    "opera": ("opera.exe",),
    "visual studio code": ("code.exe",),
    "code": ("code.exe",),
    "notepad": ("notepad.exe",),
    "calculator": ("calculatorapp.exe", "calculator.exe", "calc.exe"),
    "paint": ("mspaint.exe",),
    "spotify": ("spotify.exe",),
    "discord": ("discord.exe",),
    "slack": ("slack.exe",),
    "telegram": ("telegram.exe",),
    "whatsapp": ("whatsapp.exe",),
    "zoom": ("zoom.exe",),
    "teams": ("teams.exe", "ms-teams.exe"),
    "vlc": ("vlc.exe",),
    "word": ("winword.exe",),
    "microsoft word": ("winword.exe",),
    "excel": ("excel.exe",),
    "microsoft excel": ("excel.exe",),
    "powerpoint": ("powerpnt.exe",),
    "outlook": ("outlook.exe",),
    "onenote": ("onenote.exe",),
    "steam": ("steam.exe",),
    "obs": ("obs64.exe",),
    "obs studio": ("obs64.exe",),
    "photoshop": ("photoshop.exe",),
    "blender": ("blender.exe",),
    "cmd": ("cmd.exe",),
    "command prompt": ("cmd.exe",),
    "powershell": ("powershell.exe",),
    "windows terminal": ("windowsterminal.exe", "wt.exe"),
}

_EXE_FALLBACKS: dict[str, list[str]] = {
    "chrome.exe": [
        r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
        r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
        r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    ],
    "msedge.exe": [
        r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
        r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    ],
    "firefox.exe": [
        r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
        r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe",
    ],
    "brave.exe": [r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe"],
    "code.exe": [r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe"],
    "spotify.exe": [r"%AppData%\Spotify\Spotify.exe"],
    "discord.exe": [r"%LocalAppData%\Discord\Update.exe"],
    "opera.exe": [
        r"%LocalAppData%\Programs\Opera\opera.exe",
        r"%ProgramFiles%\Opera\opera.exe",
        r"%ProgramFiles(x86)%\Opera\opera.exe",
    ],
}


def _expand(path: str) -> str:
    return os.path.expandvars(os.path.expanduser(path))


def _clean_name(name: str) -> str:
    value = name.lower().strip()
    value = re.sub(r"^(?:the|my|a|an)\s+", "", value)
    value = re.sub(r"\s+(?:app|application|program|folder|directory)$", "", value)
    value = re.sub(r"\s+for\s+me$", "", value)
    value = re.sub(r"\s+", " ", value).strip(" .,!?:;")
    return value


_PAGE_WORD_RE = re.compile(
    r"\b(?:the\s+)?(?:page|screen|tab|section|website|web site|site)\b", re.IGNORECASE
)
_SITE_SUFFIX_RE = re.compile(r"(?:\s+|\.)(?:com|org|net|io|co|in|dev)$", re.IGNORECASE)
_URL_LIKE_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?$", re.IGNORECASE
)


def _strip_page_words(text: str) -> str:
    value = _PAGE_WORD_RE.sub(" ", text or "")
    value = re.sub(r"\s+", " ", value).strip(" .,!?:;")
    return value


def site_lookup(name: str) -> tuple[str, str] | None:
    """Return ``(url, site_label)`` for a known website or domain."""
    cleaned = _clean_name(name)
    if not cleaned:
        return None
    if _URL_LIKE_RE.match(cleaned):
        url = cleaned if cleaned.startswith(("http://", "https://")) else f"https://{cleaned}"
        host = re.sub(r"^https?://(?:www\.)?", "", url).split("/")[0]
        return url, host
    candidates = [cleaned]
    stripped = _SITE_SUFFIX_RE.sub("", cleaned)
    if stripped and stripped != cleaned:
        candidates.append(stripped)
    for candidate in candidates:
        if candidate in SITES:
            return SITES[candidate], candidate
    return None


def site_page_target(site: str, page: str) -> tuple[str, str, str] | None:
    """Resolve "login page on github" to a real URL.

    Returns ``(url, site_label, page_label)``.
    """
    resolved = site_lookup(site)
    site_clean = _SITE_SUFFIX_RE.sub("", _clean_name(site))
    page_clean = _strip_page_words(page)
    page_clean = re.sub(r"^(?:the|my|a|an)\s+", "", page_clean).strip()

    if not resolved:
        browser_pages = {
            "settings": "settings",
            "history": "history",
            "downloads": "downloads",
            "extensions": "extensions",
            "passwords": "passwords",
            "bookmarks": "bookmarks",
        }
        target_page = browser_pages.get(page_clean)
        if site_clean in {"chrome", "google chrome"} and target_page:
            return f"chrome://{target_page}", "chrome", page_clean
        if site_clean in {"edge", "microsoft edge"} and target_page:
            return f"edge://{target_page}", "edge", page_clean
        return None

    base, site_label = resolved
    if not page_clean or page_clean in {"home", "main"}:
        return base, site_label, site_label

    special = SITE_PAGES.get((site_label, page_clean))
    if special:
        url = special if special.startswith("http") else base.rstrip("/") + special
        return url, site_label, page_clean

    path = PAGE_PATHS.get(page_clean)
    if path is None:
        path = "/" + re.sub(r"[^a-z0-9]+", "-", page_clean).strip("-")
    return base.rstrip("/") + path, site_label, page_clean


def resolve_web_target(
    text: str, context_site: str | None = None
) -> tuple[str, str, str] | None:
    """Best-effort mapping of a typed open target to a website URL."""
    had_page_word = bool(_PAGE_WORD_RE.search(text or ""))
    cleaned = _strip_page_words(_clean_name(text))
    if not cleaned:
        return None

    direct = site_lookup(cleaned)
    if direct:
        return direct[0], direct[1], direct[1]

    # "chrome history", "edge downloads", "google chrome settings"
    for browser_name in (
        "google chrome",
        "microsoft edge",
        "chrome",
        "edge",
        "firefox",
        "brave",
        "opera",
    ):
        prefix = browser_name + " "
        if not cleaned.startswith(prefix):
            continue
        page = cleaned[len(prefix) :].strip()
        resolved = site_page_target(browser_name, page)
        if resolved:
            return resolved

    # "login page in github", "settings on github"
    match = re.match(r"^(.+?)\s+(?:in|on|of|from|for)\s+(.+)$", cleaned)
    if match:
        page, site = match.group(1).strip(), match.group(2).strip()
        resolved = site_page_target(site, page)
        if resolved:
            return resolved

    # "github login", "youtube studio"
    for site_name in sorted(SITES, key=len, reverse=True):
        if not cleaned.startswith(site_name + " "):
            continue
        page = cleaned[len(site_name) + 1 :].strip()
        known_page = (
            page in PAGE_PATHS
            or (site_name, page) in SITE_PAGES
            or page.endswith((" page", " screen", " tab"))
        )
        if not known_page:
            continue
        resolved = site_page_target(site_name, page)
        if resolved:
            return resolved

    # "open the login page" after github was already opened. Only apply this
    # to page-like requests, never to arbitrary words.
    if context_site and (
        had_page_word or cleaned in PAGE_PATHS or cleaned in {"profile", "issues", "pulls"}
    ):
        resolved = site_page_target(context_site, cleaned)
        if resolved:
            return resolved

    if _URL_LIKE_RE.match(cleaned):
        url = cleaned if cleaned.startswith(("http://", "https://")) else f"https://{cleaned}"
        host = re.sub(r"^https?://(?:www\.)?", "", url).split("/")[0]
        return url, host, host

    return None


def _match_score(query: str, choice: str) -> float:
    """Conservative similarity that ignores WRatio's bad partial matches."""
    query = query.lower().strip()
    choice = choice.lower().strip()
    if query == choice:
        return 100.0
    score = max(fuzz.ratio(query, choice), fuzz.token_sort_ratio(query, choice))
    query_words = [word for word in query.split() if len(word) > 2]
    choice_words = [word for word in choice.split() if len(word) > 2]
    if query_words and set(query_words) <= set(choice_words):
        score = max(score, 88.0 - 1.5 * max(0, len(choice_words) - len(query_words)))
    # WRatio is useful for typos, but only when the two names are comparable in
    # length. Otherwise it matches tiny fragments of long shortcut names.
    if abs(len(query) - len(choice)) <= max(2, len(query) // 5):
        score = max(score, fuzz.WRatio(query, choice) * 0.95)
    return score


def _best_name(query: str, names: list[str]) -> tuple[str, float] | None:
    best: tuple[str, float] | None = None
    for name in names:
        score = _match_score(query, name)
        if best is None or score > best[1]:
            best = (name, score)
    if best is None or best[1] < 84.0:
        return None
    return best


class AppCatalog:
    def __init__(self) -> None:
        self._start_menu: dict[str, str] = {}
        self._indexed = False

    # ------------------------------------------------------------------
    def _index_start_menu(self) -> None:
        if self._indexed:
            return
        self._indexed = True
        roots = [
            Path(os.environ.get("ProgramData", r"C:\ProgramData"))
            / "Microsoft/Windows/Start Menu/Programs",
            Path(os.environ.get("APPDATA", ""))
            / "Microsoft/Windows/Start Menu/Programs",
        ]
        skip_words = (
            "uninstall",
            "readme",
            "read me",
            "help",
            "website",
            "documentation",
            "license",
            "release notes",
            "changelog",
            "update",
            "setup",
            "install",
            "what is new",
            "whats new",
            "latest version",
            "version history",
            "manual",
        )
        for root in roots:
            if not root.exists():
                continue
            try:
                files = list(root.rglob("*.lnk")) + list(root.rglob("*.url"))
            except OSError:
                continue
            for path in files:
                name = _clean_name(path.stem)
                if not name or any(word in name for word in skip_words):
                    continue
                self._start_menu.setdefault(name, str(path))

    # ------------------------------------------------------------------
    def available_names(self) -> list[str]:
        self._index_start_menu()
        names = set(self._start_menu)
        names.update(SITES)
        names.update(FOLDERS)
        names.update(SETTINGS)
        names.update(EXE_ALIASES)
        return sorted(names)

    # ------------------------------------------------------------------
    def resolve(self, name: str) -> AppTarget:
        cleaned = _clean_name(name)
        if not cleaned:
            return AppTarget("unknown", "", name)

        self._index_start_menu()

        if cleaned in SETTINGS:
            return AppTarget("uri", SETTINGS[cleaned], cleaned)

        # Real installed apps win over folders with similar names ("photos").
        if cleaned in self._start_menu:
            return AppTarget("path", self._start_menu[cleaned], cleaned)
        if cleaned in EXE_ALIASES:
            return AppTarget("exe", EXE_ALIASES[cleaned], cleaned)
        if cleaned in SITES:
            return AppTarget("url", SITES[cleaned], cleaned)
        if cleaned in FOLDERS:
            return AppTarget("path", FOLDERS[cleaned], cleaned)

        # explicit hints (e.g. "code" -> "visual studio code")
        hinted = NAME_HINTS.get(cleaned, cleaned)

        # exact start-menu hit
        if hinted in self._start_menu:
            return AppTarget("path", self._start_menu[hinted], hinted)

        # browser fallback even when there is no Start-menu shortcut
        browser = BROWSER_EXES.get(cleaned) or BROWSER_EXES.get(hinted)
        if browser:
            for candidate in _EXE_FALLBACKS.get(browser, []):
                expanded = _expand(candidate)
                if os.path.exists(expanded):
                    return AppTarget("exe", expanded, Path(expanded).stem)
            on_path = shutil.which(browser)
            if on_path:
                return AppTarget("exe", on_path, Path(on_path).stem)

        # browser/app fallbacks
        if hinted.endswith(".exe"):
            for candidate in _EXE_FALLBACKS.get(hinted, []):
                expanded = _expand(candidate)
                if os.path.exists(expanded):
                    return AppTarget("exe", expanded, Path(expanded).stem)

        for exe, candidates in _EXE_FALLBACKS.items():
            if hinted in exe or exe.replace(".exe", "") == hinted:
                for candidate in candidates:
                    expanded = _expand(candidate)
                    if os.path.exists(expanded):
                        return AppTarget("exe", expanded, Path(expanded).stem)

        on_path = shutil.which(hinted)
        if on_path:
            return AppTarget("exe", on_path, Path(on_path).stem)

        # Conservative fuzzy match over every known target. WRatio alone used
        # to match unrelated phrases to long shortcut names such as WinRAR's
        # "What is new in the latest version".
        candidates = (
            set(self._start_menu)
            | set(EXE_ALIASES)
            | set(SITES)
            | set(FOLDERS)
            | set(SETTINGS)
            | set(NAME_HINTS.values())
            | {exe[:-4] for exe in _EXE_FALLBACKS}
        )
        match = _best_name(hinted, list(candidates))
        if match:
            found, score = match
            if found in self._start_menu:
                return AppTarget("path", self._start_menu[found], found, score)
            if found in EXE_ALIASES:
                return AppTarget("exe", EXE_ALIASES[found], found, score)
            if found in SITES:
                return AppTarget("url", SITES[found], found, score)
            if found in FOLDERS:
                return AppTarget("path", FOLDERS[found], found, score)
            if found in SETTINGS:
                return AppTarget("uri", SETTINGS[found], found, score)
            if (found in NAME_HINTS.values() or found in {e[:-4] for e in _EXE_FALLBACKS}) and found != hinted:
                return self.resolve(found)

        # if it looks like a domain, treat it as a URL
        if _URL_LIKE_RE.match(cleaned):
            url = cleaned if cleaned.startswith(("http://", "https://")) else f"https://{cleaned}"
            return AppTarget("url", url, cleaned)

        return AppTarget("unknown", "", name)

    # ------------------------------------------------------------------
    def open(self, name: str) -> tuple[bool, str, AppTarget]:
        target = self.resolve(name)
        if target.kind == "unknown":
            return (False, f"I couldn't find an app called {name}.", target)
        try:
            if target.kind == "url":
                webbrowser.open(target.target)
            elif target.kind == "uri":
                os.startfile(target.target)  # type: ignore[attr-defined]
            elif target.kind == "exe":
                exe = _expand(target.target)
                if not os.path.exists(exe) and shutil.which(exe):
                    exe = shutil.which(exe) or exe
                os.startfile(exe)  # type: ignore[attr-defined]
            elif str(target.target).lower().startswith("shell:"):
                # shell: namespaces (This PC, Recycle Bin) must be opened by Explorer.
                subprocess.Popen(["explorer", target.target], close_fds=True)
            else:
                os.startfile(_expand(target.target))  # type: ignore[attr-defined]
            return (True, f"Opening {target.display}.", target)
        except Exception as exc:
            log.warning("Could not open %s: %s", target.target, exc)
            return (False, f"I couldn't open {target.display}.", target)

    # ------------------------------------------------------------------
    def _browser_exe(self, browser: str) -> str | None:
        exe_name = BROWSER_EXES.get(_clean_name(browser))
        if not exe_name:
            return None
        candidates: list[str] = []
        on_path = shutil.which(exe_name)
        if on_path:
            candidates.append(on_path)
        candidates.extend(_expand(path) for path in _EXE_FALLBACKS.get(exe_name, []))
        for exe in candidates:
            if os.path.exists(exe):
                return exe
        return None

    def open_in_browser(self, url: str, browser: str) -> bool:
        """Open ``url`` in a named browser, returning False if it isn't found."""
        exe = self._browser_exe(browser)
        if not exe:
            return False
        try:
            subprocess.Popen([exe, url], close_fds=True)
            return True
        except Exception as exc:
            log.warning("could not launch %s: %s", exe, exc)
            return False

    def open_private(self, browser: str = "chrome") -> bool:
        """Open a private/incognito window in a named browser."""
        cleaned = _clean_name(browser)
        exe = self._browser_exe(cleaned)
        if not exe:
            exe = self._browser_exe("chrome") or self._browser_exe("edge")
        if not exe:
            return False
        name = Path(exe).name.lower()
        flag = "--inprivate" if "msedge" in name else "--private" if "opera" in name else "--incognito"
        try:
            subprocess.Popen([exe, flag], close_fds=True)
            return True
        except Exception as exc:
            log.warning("could not launch private window: %s", exc)
            return False

    # ------------------------------------------------------------------
    def close(self, name: str) -> tuple[bool, str]:
        target = self.resolve(name)
        hints = PROCESS_HINTS.get(_clean_name(name), ())
        if not hints and target.kind == "exe":
            hints = (Path(target.target).name,)
        if not hints and target.kind in {"path", "exe"}:
            hints = (Path(target.target).stem + ".exe",)

        running = list(psutil.process_iter(["name", "exe"]))
        victims = []
        for proc in running:
            try:
                pname = (proc.info.get("name") or "").lower()
                if not pname or pname in PROTECTED_PROCESSES:
                    continue
                if hints:
                    if pname in {h.lower() for h in hints}:
                        victims.append(proc)
                else:
                    query = _clean_name(name)
                    if fuzz.WRatio(query, Path(pname).stem) >= 88:
                        victims.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        if not victims:
            return (False, f"{name.title()} doesn't seem to be running.")

        closed = 0
        for proc in victims:
            try:
                proc.terminate()
                closed += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        time.sleep(0.6)
        for proc in victims:
            try:
                if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                    proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if closed:
            return (True, f"Closed {name.title()}.")
        return (False, f"I couldn't close {name.title()}.")

    # ------------------------------------------------------------------
    def focus(self, name: str) -> bool:
        query = NAME_HINTS.get(_clean_name(name), _clean_name(name))
        try:
            user32 = ctypes.windll.user32
            matches: list[tuple[int, str]] = []
            enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

            def callback(hwnd, _lparam):
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 1:
                    return True
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buffer, length + 1)
                title = buffer.value
                if title:
                    matches.append((int(hwnd), title))
                return True

            user32.EnumWindows(enum_proc(callback), 0)
            best = process.extractOne(query, [t for _, t in matches], scorer=fuzz.WRatio, score_cutoff=60)
            if not best:
                return False
            title = best[0]
            hwnd = next(h for h, t in matches if t == title)
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            return True
        except Exception as exc:
            log.debug("focus failed: %s", exc)
            return False
