"""Search, validate and download subtitles.

The downloader never trusts a search result blindly: every file is fetched,
decoded and checked for the right language script, a plausible movie runtime,
enough cues, and junk/advert lines.  Only a file that passes those checks is
saved, so a reply can never claim a download that did not really happen.

Sources:
* ``subtitlevideo.com`` - aggregates OpenSubtitles/SubDL and exposes direct SRT
  links (this is the best source for full native-language subtitles).
* ``opensubtitles.org`` XML-RPC - ratings and download counts; occasional
  trailer-only files are filtered out by the validation step.
"""
from __future__ import annotations

import gzip
import html
import io
import json
import logging
import math
import re
import unicodedata
import xmlrpc.client
import zipfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from .. import paths

log = logging.getLogger(__name__)

OPENSUBTITLES_XMLRPC = "https://api.opensubtitles.org/xml-rpc"
SUBTITLEVIDEO = "https://subtitlevideo.com"
USER_AGENT = "JimmySubtitle v1.0"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120 Safari/537.36"
    )
}
_TIMEOUT = 40.0
_MAX_CANDIDATES = 8
_MAX_RUNTIME = 6 * 60 * 60  # ignore absurd cues such as 99:59:57


# ---------------------------------------------------------------------------
# Languages
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Language:
    name: str
    os_code: str
    wyzie: str
    slug: str
    scripts: tuple[str, ...]
    min_ratio: float = 0.5


LANGUAGES: dict[str, Language] = {
    item.name: item
    for item in (
        Language("hindi", "hin", "hi", "hindi", ("devanagari",), 0.5),
        Language("english", "eng", "en", "english", ("latin",), 0.6),
        Language("tamil", "tam", "ta", "tamil", ("tamil",), 0.5),
        Language("telugu", "tel", "te", "telugu", ("telugu",), 0.5),
        Language("malayalam", "mal", "ml", "malayalam", ("malayalam",), 0.5),
        Language("bengali", "ben", "bn", "bengali", ("bengali",), 0.5),
        Language("marathi", "mar", "mr", "marathi", ("devanagari",), 0.5),
        Language("punjabi", "pun", "pa", "punjabi", ("gurmukhi",), 0.5),
        Language("urdu", "urd", "ur", "urdu", ("arabic",), 0.5),
        Language("arabic", "ara", "ar", "arabic", ("arabic",), 0.5),
        Language("spanish", "spa", "es", "spanish", ("latin",), 0.6),
        Language("french", "fre", "fr", "french", ("latin",), 0.6),
        Language("german", "ger", "de", "german", ("latin",), 0.6),
        Language("italian", "ita", "it", "italian", ("latin",), 0.6),
        Language("portuguese", "por", "pt", "portuguese", ("latin",), 0.6),
        Language("russian", "rus", "ru", "russian", ("cyrillic",), 0.5),
        Language("turkish", "tur", "tr", "turkish", ("latin",), 0.6),
        Language("indonesian", "ind", "id", "indonesian", ("latin",), 0.6),
        Language("japanese", "jpn", "ja", "japanese", ("cjk",), 0.25),
        Language("korean", "kor", "ko", "korean", ("cjk",), 0.25),
        Language("chinese", "chi", "zh", "chinese", ("cjk",), 0.25),
    )
}

_SCRIPT_RANGES: dict[str, tuple[tuple[int, int], ...]] = {
    "devanagari": ((0x0900, 0x097F),),
    "tamil": ((0x0B80, 0x0BFF),),
    "telugu": ((0x0C00, 0x0C7F),),
    "malayalam": ((0x0D00, 0x0D7F),),
    "bengali": ((0x0980, 0x09FF),),
    "gurmukhi": ((0x0A00, 0x0A7F),),
    "arabic": ((0x0600, 0x06FF), (0x0750, 0x077F)),
    "cyrillic": ((0x0400, 0x04FF),),
    "cjk": ((0x3040, 0x30FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xAC00, 0xD7AF)),
}


def resolve_language(value: str | None) -> Language | None:
    """Map ``hindi``/``hi``/``hin`` (any case) to a :class:`Language`."""
    if not value:
        return None
    key = value.strip().lower()
    if key in LANGUAGES:
        return LANGUAGES[key]
    for language in LANGUAGES.values():
        if key in (language.os_code, language.wyzie, language.slug):
            return language
    return None


# ---------------------------------------------------------------------------
# Data objects
# ---------------------------------------------------------------------------
class SubtitleError(RuntimeError):
    """A subtitle could not be found or did not pass validation."""


class SubtitleRejected(ValueError):
    """A candidate file exists but is unusable (for example, a trailer)."""


@dataclass
class Candidate:
    source: str
    url: str
    title: str = ""
    language: str = ""
    release: str = ""
    rating: float = 0.0
    downloads: int = 0
    year: str = ""


@dataclass
class SubtitleStats:
    cues: int
    duration: float
    script_ratio: float
    spam_ratio: float
    clean_text: str


@dataclass
class SubtitleFile:
    path: Path
    language: str
    cues: int
    duration: float
    source: str
    release: str = ""


@dataclass
class Cue:
    start: float
    end: float
    text: str


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
_TIMESTAMP = re.compile(
    r"^\s*(\d{1,3}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*"
    r"(\d{1,3}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})"
)
_TAG = re.compile(r"</?[a-zA-Z][^>]*>")
_ASS_OVERRIDE = re.compile(r"\{\\[^}]*\}")
_SPACES = re.compile(r"[ \t]+")
_SPAM_RE = re.compile(
    r"(?:https?://|www\.|\b[a-z0-9-]+\.(?:com|net|org|me|xyz|in|tv|cc|link|site)\b|"
    r"telegram|whatsapp|instagram|facebook|subscribe|poker|slot|bandar|bonus|promo|"
    r"iklan|adult|porn|xxx)",
    re.IGNORECASE,
)


def _section(parts: tuple[str, ...]) -> float:
    hours, minutes, seconds, fraction = parts
    millis = int(fraction.ljust(3, "0")[:3])
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + millis / 1000


def _clean_line(line: str) -> str:
    line = _ASS_OVERRIDE.sub("", line)
    line = _TAG.sub("", line)
    line = html.unescape(line)
    line = line.replace("\\N", "\n").replace("\\n", "\n")
    return _SPACES.sub(" ", line).strip()


def parse_cues(text: str) -> list[Cue]:
    """Parse SRT or WebVTT, tolerating missing blank lines and BOMs."""
    text = (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    cues: list[Cue] = []
    index = 0
    while index < len(lines):
        match = _TIMESTAMP.match(lines[index])
        if not match:
            index += 1
            continue
        start = _section(match.groups()[:4])
        end = _section(match.groups()[4:])
        index += 1
        body: list[str] = []
        while index < len(lines):
            line = lines[index]
            if _TIMESTAMP.match(line):
                break
            if not line.strip():
                if body:
                    break
                index += 1
                continue
            if line.strip().isdigit() and not body:
                break
            if line.strip().isdigit() and body:
                break
            cleaned = _clean_line(line)
            if cleaned:
                body.append(cleaned)
            index += 1
        joined = " ".join(body).strip()
        if joined and end > start:
            cues.append(Cue(start, end, joined))
    return cues


def _script_ratio(text: str, language: Language) -> float:
    letters = [char for char in text if char.isalpha()]
    if not letters:
        return 0.0
    if "latin" in language.scripts:
        matched = [char for char in letters if "a" <= char.lower() <= "z"]
    else:
        ranges = tuple(
            span for script in language.scripts for span in _SCRIPT_RANGES.get(script, ())
        )
        matched = [
            char
            for char in letters
            if any(low <= ord(char) <= high for low, high in ranges)
        ]
    return len(matched) / len(letters)


def analyse_subtitle(text: str, language: Language) -> SubtitleStats:
    """Validate a subtitle payload; raise :class:`SubtitleRejected` if unusable."""
    cues = [
        cue
        for cue in parse_cues(text)
        if cue.text and 0 <= cue.start < cue.end <= _MAX_RUNTIME
    ]
    if len(cues) < 60:
        raise SubtitleRejected("too few subtitles (likely a trailer or incomplete file)")
    duration = max(cue.end for cue in cues)
    if duration < 240:
        raise SubtitleRejected("runtime is too short to be a full movie")

    script_ratio = _script_ratio(" ".join(cue.text for cue in cues), language)
    if script_ratio < language.min_ratio:
        raise SubtitleRejected(f"it does not look like {language.name}")

    spam = [cue for cue in cues if _SPAM_RE.search(cue.text)]
    spam_ratio = len(spam) / len(cues)
    if len(spam) >= 12 and spam_ratio > 0.08:
        raise SubtitleRejected("it is filled with adverts or junk lines")

    clean = [cue for cue in cues if not _SPAM_RE.search(cue.text)]
    if len(clean) < 60:
        raise SubtitleRejected("almost every line was an advert")
    return SubtitleStats(
        cues=len(clean),
        duration=max(cue.end for cue in clean),
        script_ratio=script_ratio,
        spam_ratio=spam_ratio,
        clean_text=build_srt(clean),
    )


def _stamp(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    millis = int(round(seconds * 1000))
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, ms = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def build_srt(cues: list[Cue]) -> str:
    blocks = []
    for number, cue in enumerate(cues, start=1):
        body = cue.text.strip()
        if not body:
            continue
        blocks.append(f"{number}\n{_stamp(cue.start)} --> {_stamp(cue.end)}\n{body}\n")
    return "\n".join(blocks)


def retime_file(path: Path, offset: float) -> Path:
    """Shift every cue by ``offset`` seconds (positive = later) in place."""
    if not path.exists():
        raise SubtitleError("the downloaded subtitle file is gone")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    cues = parse_cues(text)
    if not cues:
        raise SubtitleError("that file has no readable subtitle cues")
    shifted = [
        Cue(max(0.0, cue.start + offset), max(0.2, cue.end + offset), cue.text)
        for cue in cues
    ]
    path.write_text(build_srt(shifted), encoding="utf-8-sig")
    return path


# ---------------------------------------------------------------------------
# Network helpers
# ---------------------------------------------------------------------------
def _decode_payload(raw: bytes) -> str:
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except OSError as exc:
            raise SubtitleRejected("the download was not a readable gzip file") from exc
    if raw[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                names = [
                    name
                    for name in archive.namelist()
                    if name.lower().endswith((".srt", ".vtt"))
                ]
                if not names:
                    raise SubtitleRejected("the zip has no .srt or .vtt inside")
                raw = archive.read(names[0])
        except zipfile.BadZipFile as exc:
            raise SubtitleRejected("the download was a broken zip file") from exc
    for encoding in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _fetch(candidate: Candidate) -> str:
    response = httpx.get(
        candidate.url, headers=_HEADERS, follow_redirects=True, timeout=_TIMEOUT
    )
    response.raise_for_status()
    return _decode_payload(response.content)


class _TimeoutTransport(xmlrpc.client.SafeTransport):
    def __init__(self, timeout: float) -> None:
        super().__init__()
        self.timeout = timeout

    def make_connection(self, host):  # noqa: ANN001 - stdlib hook
        connection = super().make_connection(host)
        connection.timeout = self.timeout
        return connection


def _opensubtitles_token(server) -> str:  # noqa: ANN001 - xmlrpc proxy
    status = ""
    for user_agent in (USER_AGENT, "JimmySubtitle/1.0", "TemporaryUserAgent"):
        try:
            result = server.LogIn("", "", "en", user_agent)
        except Exception as exc:  # pragma: no cover - network dependent
            status = str(exc)
            continue
        status = str(result.get("status", ""))
        if status.startswith("200") and result.get("token"):
            return str(result["token"])
    raise SubtitleError(f"OpenSubtitles login failed ({status or 'no response'})")


def search_opensubtitles(
    movie: str, language: Language, year: int | None = None
) -> list[Candidate]:
    server = xmlrpc.client.ServerProxy(
        OPENSUBTITLES_XMLRPC,
        transport=_TimeoutTransport(_TIMEOUT),
        allow_none=True,
    )
    token = _opensubtitles_token(server)
    try:
        result = server.SearchSubtitles(
            token, [{"query": movie, "sublanguageid": language.os_code}]
        )
    finally:
        try:
            server.LogOut(token)
        except Exception:  # pragma: no cover - best effort
            pass
    rows = (result.get("data") or []) if isinstance(result, dict) else []
    candidates: list[Candidate] = []
    for row in rows:
        url = (row.get("SubDownloadLink") or "").strip()
        if not url:
            continue
        try:
            rating = float(row.get("SubRating") or 0)
        except ValueError:
            rating = 0.0
        try:
            downloads = int(row.get("SubDownloadsCnt") or 0)
        except ValueError:
            downloads = 0
        title = (row.get("SubFileName") or "").strip()
        candidates.append(
            Candidate(
                source="OpenSubtitles",
                url=url,
                title=title,
                language=language.name,
                release=(row.get("MovieReleaseName") or "").strip(),
                rating=rating,
                downloads=downloads,
                year=str(row.get("MovieYear") or ""),
            )
        )
    return candidates


def _slug(movie: str) -> str:
    value = unicodedata.normalize("NFKD", movie)
    value = value.encode("ascii", "ignore").decode("ascii")
    value = value.lower().replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value


def _number(pattern: str, text: str) -> int:
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return 0
    try:
        return int(re.sub(r"[^\d]", "", match.group(1)) or 0)
    except ValueError:
        return 0


def search_subtitlevideo(
    movie: str, language: Language, year: int | None = None
) -> list[Candidate]:
    slug = _slug(movie)
    if not slug:
        return []
    pages = []
    if year:
        pages.append(f"{SUBTITLEVIDEO}/subtitles/{slug}-{year}/{language.slug}")
    pages.append(f"{SUBTITLEVIDEO}/subtitles/{slug}/{language.slug}")

    for page in pages:
        try:
            response = httpx.get(
                page, headers=_HEADERS, follow_redirects=True, timeout=_TIMEOUT
            )
        except Exception as exc:  # pragma: no cover - network dependent
            log.debug("subtitlevideo lookup failed for %s: %s", page, exc)
            continue
        if response.status_code != 200 or "sub.wyzie.io" not in response.text:
            continue

        candidates: list[Candidate] = []
        seen: set[str] = set()
        for match in re.finditer(
            r'<a[^>]+href="([^"]*sub\.wyzie\.io[^"]*)"[^>]*>', response.text
        ):
            url = html.unescape(match.group(1))
            if url in seen:
                continue
            seen.add(url)
            before = response.text[max(0, match.start() - 2500) : match.start()]
            before = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", before)))
            title = ""
            named = re.findall(
                r"Download\s+(.{0,140}?)\s+(?:HI|HINDI|EN|ENGLISH|TA|TAMIL|TE|TELUGU)\s+Wyzie",
                before,
                re.IGNORECASE,
            )
            if named:
                title = named[-1].strip()
            else:
                fallback = re.findall(r"Download\s+(.{0,140})$", before)
                if fallback:
                    title = fallback[-1].strip()
            candidates.append(
                Candidate(
                    source="SubtitleVideo",
                    url=url,
                    title=title,
                    language=language.name,
                    release=title,
                    downloads=_number(r"([\d,]{3,})\s+downloads", before),
                )
            )
        if candidates:
            return candidates
    return []


# ---------------------------------------------------------------------------
# Selection + saving
# ---------------------------------------------------------------------------
def _priority(candidate: Candidate) -> float:
    """Lower is tried first: likely full releases before trailers/ad files."""
    title = (candidate.title or "").lower()
    score = 0.0
    if re.search(r"trailer|teaser|sample|promo|preview", title):
        score += 100
    if re.fullmatch(r"hindi\d*\.(vtt|srt)", title):
        score += 40
    if candidate.source == "SubtitleVideo":
        score -= 10
    score -= min(candidate.rating, 10) * 2
    score -= min(math.log1p(candidate.downloads), 12)
    return score


def _score(
    stats: SubtitleStats, candidate: Candidate, movie_year: int | None
) -> float:
    score = min(stats.cues, 2500) / 100
    score += min(stats.duration, 9000) / 1200
    score += min(candidate.rating, 10) * 1.5
    score += min(math.log1p(candidate.downloads), 12) / 2
    if candidate.source == "SubtitleVideo":
        score += 3
    if re.search(r"trailer|teaser|sample|promo", candidate.title, re.IGNORECASE):
        score -= 20
    if movie_year and candidate.year.isdigit() and int(candidate.year) == movie_year:
        score += 2
    if stats.script_ratio >= 0.9:
        score += 2
    return score


def downloads_dir() -> Path:
    folder = Path.home() / "Downloads"
    return folder if folder.is_dir() else Path.home()


def _safe_name(movie: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", movie)
    value = re.sub(r"\s+", " ", value).strip(" .")
    return value[:80] or "subtitle"


def save_subtitle(
    text: str, movie: str, language: Language, year: int | None, dest: Path | None = None
) -> Path:
    folder = dest or downloads_dir()
    folder.mkdir(parents=True, exist_ok=True)
    title = _safe_name(movie)
    suffix = f" ({year})" if year else ""
    target = folder / f"{title}{suffix} - {language.name.title()}.srt"
    number = 2
    while target.exists():
        target = folder / f"{title}{suffix} - {language.name.title()} ({number}).srt"
        number += 1
    target.write_text(text, encoding="utf-8-sig")
    return target


# ---------------------------------------------------------------------------
# Last-download state (survives restarts so follow-ups stay truthful)
# ---------------------------------------------------------------------------
def _state_file() -> Path:
    return paths.data_dir() / "last_subtitle.json"


def save_last(result: SubtitleFile) -> None:
    try:
        paths.ensure_dirs()
        _state_file().write_text(
            json.dumps(
                {
                    "path": str(result.path),
                    "language": result.language,
                    "cues": result.cues,
                    "duration": result.duration,
                    "source": result.source,
                    "release": result.release,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except OSError as exc:  # pragma: no cover - disk issues
        log.debug("could not save subtitle state: %s", exc)


def load_last() -> SubtitleFile | None:
    """Return the last downloaded subtitle, even if the file was later removed.

    Keeping the record when the file is gone lets Jimmy answer "it was deleted"
    instead of silently forgetting the download.
    """
    try:
        raw = _state_file().read_text(encoding="utf-8")
        data = json.loads(raw)
        path = Path(str(data.get("path", "")))
        if not str(path):
            return None
        return SubtitleFile(
            path=path,
            language=str(data.get("language") or ""),
            cues=int(data.get("cues") or 0),
            duration=float(data.get("duration") or 0),
            source=str(data.get("source") or ""),
            release=str(data.get("release") or ""),
        )
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def _load_all(
    movie: str,
    language: Language,
    year: int | None,
    searchers,
    errors: list[str],
) -> list[Candidate]:
    candidates: list[Candidate] = []
    for searcher in searchers:
        try:
            candidates.extend(searcher(movie, language, year) or [])
        except Exception as exc:
            log.warning("subtitle source %s failed: %s", getattr(searcher, "__name__", searcher), exc)
            errors.append(f"{getattr(searcher, '__name__', 'source')}: {exc}")
    unique: dict[str, Candidate] = {}
    for candidate in candidates:
        if candidate.url:
            unique.setdefault(candidate.url, candidate)
    return list(unique.values())


def download_subtitle(
    movie: str,
    language: Language | str,
    year: int | None = None,
    dest: Path | None = None,
    *,
    searchers=None,
    fetcher=None,
) -> SubtitleFile:
    """Find the best usable subtitle and save it as SRT.

    ``searchers``/``fetcher`` are injectable for tests.  Raises
    :class:`SubtitleError` when nothing usable is found - callers must surface
    that failure instead of pretending a file was downloaded.
    """
    movie = (movie or "").strip()
    if not movie:
        raise SubtitleError("which movie should I get subtitles for?")
    resolved = resolve_language(language if isinstance(language, str) else language.name)
    if resolved is None:
        raise SubtitleError(f"I don't know the language {language!r}")

    searchers = searchers or [search_subtitlevideo, search_opensubtitles]
    fetcher = fetcher or _fetch
    source_errors: list[str] = []
    candidates = _load_all(movie, resolved, year, searchers, source_errors)
    if not candidates:
        detail = f" ({'; '.join(source_errors)})" if source_errors else ""
        raise SubtitleError(
            f"I couldn't find any {resolved.name} subtitles for {movie}{detail}. "
            "Check the movie name or try another language."
        )

    best: tuple[float, Candidate, SubtitleStats] | None = None
    rejections: list[str] = []
    for candidate in sorted(candidates, key=_priority)[:_MAX_CANDIDATES]:
        try:
            payload = fetcher(candidate)
            stats = analyse_subtitle(payload, resolved)
        except SubtitleRejected as exc:
            rejections.append(f"{candidate.source}: {exc}")
            continue
        except Exception as exc:
            log.debug("subtitle download failed for %s: %s", candidate.url, exc)
            rejections.append(f"{candidate.source}: download error")
            continue
        score = _score(stats, candidate, year)
        if best is None or score > best[0]:
            best = (score, candidate, stats)
        # A complete, clean file with lots of cues is good enough; stop early.
        if score >= 20 and stats.cues >= 300 and stats.script_ratio >= 0.8:
            break

    if best is None:
        reason = rejections[0] if rejections else "no usable files"
        raise SubtitleError(
            f"I found {len(candidates)} {resolved.name} subtitle file(s) for {movie}, "
            f"but none passed the quality check ({reason}). "
            "Try naming a specific release or another language."
        )

    _, candidate, stats = best
    path = save_subtitle(stats.clean_text, movie, resolved, year, dest)
    return SubtitleFile(
        path=path,
        language=resolved.name,
        cues=stats.cues,
        duration=stats.duration,
        source=candidate.source,
        release=candidate.release or candidate.title,
    )
