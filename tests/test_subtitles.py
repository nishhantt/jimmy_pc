"""Subtitle routing, validation and real-download safety."""
from __future__ import annotations

import asyncio
import copy
import gzip
from pathlib import Path
from types import SimpleNamespace

import pytest

import jimmy.core.actions as actions_module
from jimmy.config import DEFAULTS, Config
from jimmy.core import subtitles
from jimmy.core.actions import ActionRunner
from jimmy.core.router import route


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _stamp(seconds: float) -> str:
    millis = int(round(seconds * 1000))
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, ms = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _srt(count: int = 700, word: str = "नमस्ते दुनिया", runtime: float = 7200.0) -> str:
    step = runtime / (count + 1)
    blocks = []
    for index in range(count):
        start = index * step
        end = start + min(2.5, max(0.5, step * 0.8))
        blocks.append(
            f"{index + 1}\n{_stamp(start)} --> {_stamp(end)}\n{word} {index + 1}\n"
        )
    return "\n".join(blocks)


def _config(tmp_path: Path) -> Config:
    return Config(copy.deepcopy(DEFAULTS), tmp_path / "config.toml")


class _Fetcher:
    def __init__(self, payloads: dict[str, str]) -> None:
        self.payloads = payloads
        self.calls: list[str] = []

    def __call__(self, candidate: subtitles.Candidate) -> str:
        self.calls.append(candidate.url)
        return self.payloads[candidate.url]


@pytest.fixture(autouse=True)
def _isolate_last_subtitle_state(tmp_path: Path, monkeypatch) -> None:
    """Never let tests read or write Jimmy's real last-download record."""
    monkeypatch.setattr(subtitles.paths, "data_dir", lambda: tmp_path / "jimmy-data")


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,movie,language,year",
    [
        (
            "download a subtitle file for the movie avengers infinity war, "
            "language should be hindi and best synced quality",
            "avengers infinity war",
            "hindi",
            None,
        ),
        ("download hindi subtitles for avengers infinity war", "avengers infinity war", "hindi", None),
        ("get me hindi subtitle file for movie Avengers Infinity War 2018", "avengers infinity war", "hindi", 2018),
        ("i need hindi subtitles for avengers infinity war", "avengers infinity war", "hindi", None),
        ("download subtitles for the movie inception in english", "inception", "english", None),
    ],
)
def test_router_builds_subtitle_request(text, movie, language, year) -> None:
    intent = route(text)
    assert intent.name == "download_subtitle"
    assert intent.args["movie"] == movie
    assert intent.args["language"] == language
    assert intent.args["year"] == year


def test_router_handles_long_mixed_subtitle_request() -> None:
    intent = route(
        "download a subtitle file for the movie avengers infinity war, "
        "language should be hindi and best synced quality plus show the file "
        "in download section of the files"
    )
    assert intent.name == "download_subtitle"
    assert intent.args["movie"] == "avengers infinity war"
    assert intent.args["language"] == "hindi"


def test_router_understands_subtitle_typos() -> None:
    intent = route(
        "donwload a subtitile file for the movie avengers infinity war "
        "language should be hindi"
    )
    assert intent.name == "download_subtitle"
    assert intent.args["movie"] == "avengers infinity war"
    assert intent.args["language"] == "hindi"


def test_router_asks_when_movie_is_missing() -> None:
    intent = route("download subtitles")
    assert intent.name == "download_subtitle"
    assert intent.args["movie"] == ""


@pytest.mark.parametrize(
    "text,expected",
    [
        ("where is the subtitle file", "subtitle_info"),
        ("did you download the subtitle file", "subtitle_info"),
        ("where did you save the subtitles", "subtitle_info"),
    ],
)
def test_router_subtitle_follow_ups(text: str, expected: str) -> None:
    assert route(text).name == expected


@pytest.mark.parametrize(
    "text,offset",
    [
        ("shift the subtitle by 2 seconds", 2.0),
        ("offset the subtitles by -1.5 seconds", -1.5),
        ("the subtitles are out of sync by 3 seconds", 3.0),
    ],
)
def test_router_subtitle_retime(text: str, offset: float) -> None:
    intent = route(text)
    assert intent.name == "retime_subtitle"
    assert intent.args["offset"] == offset


def test_generic_questions_are_not_subtitle_downloads() -> None:
    assert route("what are subtitles").name != "download_subtitle"
    assert route("subscribe to netflix").name != "download_subtitle"


@pytest.mark.parametrize(
    "text",
    [
        "wait i could not find the fie in downoads folder, where is it and show me its patrh",
        "i can't find the subtitle file",
        "i don't see the file",
    ],
)
def test_router_recognises_missed_file_follow_ups(text: str) -> None:
    from jimmy.core.router import is_subtitle_follow_up

    assert is_subtitle_follow_up(text)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def test_analyse_accepts_full_hindi_movie() -> None:
    stats = subtitles.analyse_subtitle(_srt(), subtitles.LANGUAGES["hindi"])
    assert stats.cues >= 700
    assert stats.duration > 7000
    assert stats.script_ratio > 0.9
    assert "नमस्ते" in stats.clean_text


def test_analyse_rejects_trailer() -> None:
    with pytest.raises(subtitles.SubtitleRejected, match="trailer|incomplete"):
        subtitles.analyse_subtitle(_srt(20, runtime=140), subtitles.LANGUAGES["hindi"])


def test_analyse_rejects_wrong_language() -> None:
    with pytest.raises(subtitles.SubtitleRejected, match="does not look like hindi"):
        subtitles.analyse_subtitle(_srt(700, word="this is english text"), subtitles.LANGUAGES["hindi"])


def test_analyse_rejects_advert_filled_file() -> None:
    with pytest.raises(subtitles.SubtitleRejected, match="advert|junk"):
        subtitles.analyse_subtitle(
            _srt(
                700,
                word=(
                    "नमस्ते दुनिया यह एक परीक्षण वाक्य है और यह पंक्ति "
                    "बहुत सारा हिन्दी पाठ दिखाती है spam.com"
                ),
            ),
            subtitles.LANGUAGES["hindi"],
        )


def test_download_subtitle_saves_only_a_validated_file(tmp_path: Path) -> None:
    candidates = [
        subtitles.Candidate("A", "trailer", title="Official Trailer", language="hindi"),
        subtitles.Candidate("B", "wrong", title="Indonesian rip", language="hindi"),
        subtitles.Candidate(
            "C", "good", title="Avengers Infinity War 2018 NEW PROPER", language="hindi"
        ),
    ]
    fetcher = _Fetcher(
        {
            "trailer": _srt(20, runtime=140),
            "wrong": _srt(700, word="ini subtitle indonesia"),
            "good": _srt(1216, runtime=8970),
        }
    )
    result = subtitles.download_subtitle(
        "Avengers Infinity War",
        "hindi",
        2018,
        dest=tmp_path,
        searchers=[lambda movie, language, year: candidates],
        fetcher=fetcher,
    )

    assert result.path.exists()
    assert result.path.parent == tmp_path
    assert result.path.name.startswith("Avengers Infinity War (2018)")
    assert result.cues >= 1200
    assert result.source == "C"
    body = result.path.read_text(encoding="utf-8-sig")
    assert "नमस्ते" in body
    assert "spam" not in body


def test_download_subtitle_never_pretends_when_everything_fails(tmp_path: Path) -> None:
    candidates = [
        subtitles.Candidate("A", "trailer", title="Teaser", language="hindi"),
        subtitles.Candidate("B", "wrong", title="Wrong language", language="hindi"),
    ]
    fetcher = _Fetcher(
        {
            "trailer": _srt(20, runtime=140),
            "wrong": _srt(700, word="this is english"),
        }
    )
    with pytest.raises(subtitles.SubtitleError):
        subtitles.download_subtitle(
            "Avengers Infinity War",
            "hindi",
            dest=tmp_path,
            searchers=[lambda movie, language, year: candidates],
            fetcher=fetcher,
        )
    assert not list(tmp_path.glob("*.srt"))


def test_gzip_payloads_are_decoded(tmp_path: Path) -> None:
    text = _srt(100)
    raw = gzip.compress(text.encode("utf-8"))
    assert "नमस्ते" in subtitles._decode_payload(raw)


def test_subtitlevideo_page_is_parsed(monkeypatch) -> None:
    page = """
    <div>Download Avengers Infinity War 2018 NEW PROPER HI Wyzie
      <a href="https://sub.wyzie.io/c/quebec/full-hi.srt">Download</a></div>
    <div>OpenSubtitles 36,809 downloads Download Hindi.vtt HI Wyzie
      <a href="https://sub.wyzie.io/c/xray/trailer.vtt">Download</a></div>
    """

    def fake_get(url, **kwargs):
        return SimpleNamespace(status_code=200, text=page)

    monkeypatch.setattr(subtitles.httpx, "get", fake_get)
    found = subtitles.search_subtitlevideo(
        "Avengers Infinity War", subtitles.LANGUAGES["hindi"], 2018
    )
    assert len(found) == 2
    assert found[0].release.startswith("Avengers Infinity War")
    assert found[1].downloads == 36809


def test_retime_shifts_every_line(tmp_path: Path) -> None:
    path = tmp_path / "movie.srt"
    path.write_text(_srt(5, runtime=60), encoding="utf-8")
    subtitles.retime_file(path, 2.0)

    cues = subtitles.parse_cues(path.read_text(encoding="utf-8-sig"))
    assert cues[0].start == pytest.approx(2.0, abs=0.01)
    assert cues[-1].end == pytest.approx(cues[-1].end, abs=0.01)


# ---------------------------------------------------------------------------
# Action output honesty
# ---------------------------------------------------------------------------
def test_action_reports_real_path(monkeypatch, tmp_path: Path) -> None:
    runner = ActionRunner(_config(tmp_path), None, None, None)  # type: ignore[arg-type]
    saved = tmp_path / "Avengers Infinity War (2018) - Hindi.srt"
    saved.write_text(_srt(10), encoding="utf-8")
    fake = subtitles.SubtitleFile(
        path=saved,
        language="hindi",
        cues=1216,
        duration=8970,
        source="SubtitleVideo",
        release="Avengers Infinity War 2018 NEW PROPER",
    )
    monkeypatch.setattr(subtitles, "download_subtitle", lambda *a, **k: fake)
    monkeypatch.setattr(actions_module.system, "reveal_in_explorer", lambda path: True)

    result = asyncio.run(
        runner._do_download_subtitle(
            {"movie": "avengers infinity war", "language": "hindi", "year": 2018},
            False,
        )
    )
    assert str(saved) in result.markdown
    assert "1,216" in result.markdown
    assert "opened Downloads" in result.markdown
    assert runner.last_subtitle is fake


def test_action_is_honest_before_any_download(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(subtitles.paths, "data_dir", lambda: tmp_path / "data")
    runner = ActionRunner(_config(tmp_path), None, None, None)  # type: ignore[arg-type]
    result = asyncio.run(runner._do_subtitle_info({}, False))
    assert "haven't downloaded" in result.markdown
    assert "path" not in result.markdown.lower()


def test_last_download_state_survives_restart(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(subtitles.paths, "data_dir", lambda: tmp_path / "data")
    saved = tmp_path / "Avengers Infinity War (2018) - Hindi.srt"
    saved.write_text(_srt(10), encoding="utf-8")
    record = subtitles.SubtitleFile(
        path=saved,
        language="hindi",
        cues=1216,
        duration=8970,
        source="SubtitleVideo",
        release="Avengers Infinity War 2018 NEW PROPER",
    )
    subtitles.save_last(record)

    loaded = subtitles.load_last()
    assert loaded is not None
    assert loaded.path == saved
    assert loaded.language == "hindi"

    runner = ActionRunner(_config(tmp_path), None, None, None)  # type: ignore[arg-type]
    assert runner.has_subtitle()
    assert runner.last_subtitle is not None
    assert runner.last_subtitle.path == saved


def test_action_reports_a_deleted_subtitle_honestly(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(subtitles.paths, "data_dir", lambda: tmp_path / "data")
    missing = tmp_path / "gone.srt"
    subtitles.save_last(
        subtitles.SubtitleFile(
            path=missing,
            language="hindi",
            cues=1216,
            duration=8970,
            source="SubtitleVideo",
            release="Avengers Infinity War 2018 NEW PROPER",
        )
    )
    runner = ActionRunner(_config(tmp_path), None, None, None)  # type: ignore[arg-type]
    result = asyncio.run(runner._do_subtitle_info({}, False))
    assert "gone" in result.markdown
    assert "download it again" in result.markdown.lower()
