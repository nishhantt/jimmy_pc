from __future__ import annotations

from pathlib import Path

from jimmy.core.cleaner import format_bytes, is_safe_path


def test_format_bytes() -> None:
    assert format_bytes(0) == "0 B"
    assert format_bytes(1024) == "1.00 KB"
    assert format_bytes(1024 * 1024) == "1.00 MB"
    assert format_bytes(3 * 1024**3) == "3.00 GB"


def test_safe_path_only_inside_roots(tmp_path: Path) -> None:
    root = tmp_path / "cleanup"
    nested = root / "cache" / "deep"
    nested.mkdir(parents=True)
    target = nested / "file.tmp"
    target.write_text("x", encoding="utf-8")

    outside = tmp_path / "important.txt"
    outside.write_text("keep me", encoding="utf-8")

    assert is_safe_path(target, [root]) is True
    assert is_safe_path(root, [root]) is False
    assert is_safe_path(outside, [root]) is False
    assert is_safe_path(tmp_path, [root]) is False


def test_safe_path_survives_missing_file(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    ghost = root / "ghost.tmp"
    # A missing path still resolves inside the root; it is safe to consider.
    assert is_safe_path(ghost, [root]) is True
