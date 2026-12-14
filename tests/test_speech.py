from __future__ import annotations

from jimmy.core.speech_text import clean_for_speech, plain


def test_markdown_is_removed() -> None:
    result = clean_for_speech("**Hello** there, see [the docs](https://example.com) [1].")
    assert "Hello" in result
    assert "*" not in result
    assert "https://" not in result
    assert "[1]" not in result
    assert "the docs" in result


def test_urls_are_removed() -> None:
    result = clean_for_speech("Read https://example.com/page for more.")
    assert "http" not in result
    assert "Read" in result


def test_long_text_is_shortened() -> None:
    sentence = "This is a reasonably long sentence about something useful. "
    result = clean_for_speech(sentence * 40, max_chars=200)
    assert len(result) <= 280
    assert result.endswith(".")


def test_empty_input() -> None:
    assert clean_for_speech("") == ""
    assert plain("  **hi**  ") == "hi"
