from __future__ import annotations

from datetime import datetime

from jimmy.core.timeparse import parse_duration, parse_reminder


def test_durations() -> None:
    assert parse_duration("10 minutes") == 600
    assert parse_duration("in 20 mins") == 1200
    assert parse_duration("1 hour 30 minutes") == 5400
    assert parse_duration("half an hour") == 1800
    assert parse_duration("90 seconds") == 90
    assert parse_duration("2 hours") == 7200
    assert parse_duration("1.5 hours") == 5400
    assert parse_duration("five minutes") == 300
    assert parse_duration("banana") is None


def test_reminder_extracts_task_and_clock_time() -> None:
    now = datetime(2026, 12, 4, 10, 0)
    task, due = parse_reminder("call mom at 6 pm", now)
    assert task == "call mom"
    assert due is not None
    assert due.hour == 18


def test_reminder_relative_duration() -> None:
    now = datetime(2026, 12, 4, 10, 0)
    task, due = parse_reminder("to stretch in 20 minutes", now)
    assert "stretch" in task
    assert due is not None
    assert (due - now).total_seconds() == 1200


def test_reminder_without_time() -> None:
    task, due = parse_reminder("buy milk")
    assert task == "buy milk"
    assert due is None
