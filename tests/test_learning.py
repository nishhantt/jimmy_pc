"""Self-training: validated memory, honest held-out scoring, and routes."""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

from jimmy.config import DEFAULTS, Config
from jimmy.core.actions import ActionResult, ActionRunner
from jimmy.core.learning import (
    LearningReport,
    LearningService,
    IntentMemory,
    canonical_tokens,
    phrase_score,
)
from jimmy.core.models import Intent
from jimmy.core.router import route
from jimmy.core.store import Store
from jimmy.core.training import Example


class Teacher:
    """Fake local model that always returns one compact JSON label."""

    available = True

    def __init__(self, label: str = "volume_up", args: dict | None = None) -> None:
        self.label = label
        self.args = args or {}
        self.calls = 0

    async def complete(self, messages, max_tokens=None):  # noqa: ANN001
        self.calls += 1
        return json.dumps({"intent": self.label, "args": self.args})


class StubLearning:
    """Minimal learning service for dispatcher tests."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.memory = IntentMemory(store)

    async def run(self) -> LearningReport:
        return LearningReport(
            tested=2,
            learned=1,
            held_total=2,
            held_before=1,
            held_after=2,
            memory_total=1,
            duration=0.01,
        )

    def status_markdown(self) -> str:
        return "**What I've learned**\n\n- “crank it up” → `volume_up`"


def _config(tmp_path: Path) -> Config:
    return Config(copy.deepcopy(DEFAULTS), tmp_path / "config.toml")


def _store(tmp_path: Path) -> Store:
    return Store(tmp_path / "jimmy-test.db")


def test_memory_stores_dedupes_and_counts(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        assert store.remember_intent("crank the volume up", "volume_up", {}) is True
        assert store.remember_intent("crank the volume up", "volume_up", {}) is False
        assert store.learned_count() == 1
        assert store.learned_intents()[0]["intent"] == "volume_up"
    finally:
        store.close()


def test_memory_matches_paraphrases(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        store.remember_intent("would you kindly bump the volume up", "volume_up", {})
        memory = IntentMemory(store)
        found = memory.match("crank the volume higher")
        assert found is not None
        assert found.name == "volume_up"
    finally:
        store.close()


def test_memory_requires_entity_arguments_to_match(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        store.remember_intent("play some jazz", "music", {"query": "jazz"})
        memory = IntentMemory(store)
        assert memory.match("play some jazz") is not None
        # "rock" is not in the stored request, so its entity must not be reused.
        assert memory.match("play some rock") is None
    finally:
        store.close()


def test_memory_never_matches_conversational_intents(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        store.remember_intent("delete all our previous conversations", "chat", {})
        memory = IntentMemory(store)
        assert memory.match("delete all our previous conversations") is None
        assert memory.record("delete everything", Intent(name="delete_tracked", args={})) is False
    finally:
        store.close()


def test_teacher_learning_improves_held_out_accuracy(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        teacher = Teacher("volume_up")
        service = LearningService(store, teacher, max_llm_calls=5)
        report = asyncio.run(
            service.run(
                train=[Example("bounce the volume up", "volume_up")],
                held_out=[Example("crank the volume higher", "volume_up")],
            )
        )
        assert report.held_before == 0
        assert report.learned == 1
        assert report.held_after == 1
        assert report.after_pct == 100
        assert teacher.calls == 1
    finally:
        store.close()


def test_wrong_teacher_labels_are_rejected(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        service = LearningService(store, Teacher("volume_down"), max_llm_calls=5)
        report = asyncio.run(
            service.run(
                train=[Example("bounce the volume up", "volume_up")],
                held_out=[Example("crank the volume higher", "volume_up")],
            )
        )
        assert report.learned == 0
        assert report.rejected == 1
        assert report.held_after == 0
        assert store.learned_count() == 0
    finally:
        store.close()


def test_rule_handled_examples_become_anchors(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        service = LearningService(store, Teacher("media_playpause"), max_llm_calls=5)
        report = asyncio.run(
            service.run(
                train=[Example("pause the song", "media_playpause")],
                held_out=[Example("pause the track", "media_playpause")],
            )
        )
        assert report.baseline_ok == 1
        assert report.anchors == 1
        assert report.held_before == 0
        assert report.held_after == 1
    finally:
        store.close()


def test_missing_required_argument_is_rejected(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        # The catalog requires a name for open_app; an empty args object is not
        # enough to teach a usable example.
        service = LearningService(store, Teacher("open_app", {}), max_llm_calls=5)
        report = asyncio.run(
            service.run(
                train=[Example("summon spotify", "open_app")],
                held_out=[Example("summon chrome", "open_app")],
            )
        )
        assert report.learned == 0
        assert report.rejected == 1
    finally:
        store.close()


def test_canonical_tokens_and_score_are_stable() -> None:
    assert canonical_tokens("Crank the Volume UP!") == ("increase", "volume")
    assert canonical_tokens("pause the track") == ("pause", "music")
    assert phrase_score(("pause", "music"), ("pause", "music")) == 1.0
    assert phrase_score((), ("pause",)) == 0.0


def test_self_learn_and_status_routes() -> None:
    assert route("learn from your mistakes").name == "self_learn"
    assert route("run your tests").name == "self_learn"
    assert route("what did you learn today").name == "learning_status"
    assert route("show me what you learned").name == "learning_status"


def test_runtime_learning_only_records_measured_success(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        runner = ActionRunner(
            _config(tmp_path),
            store,
            apps=None,  # type: ignore[arg-type]
            answers=None,  # type: ignore[arg-type]
            learning=StubLearning(store),
        )
        intent = Intent(name="volume_up", args={}, raw="crank the volume up")

        runner._maybe_learn(intent, ActionResult(markdown="Volume is now 62%.", metric="62%"))
        assert store.learned_count() == 1

        runner._maybe_learn(
            Intent(name="volume_up", args={}, raw="crank it up"),
            ActionResult(markdown="Volume is now 70%.", metric="70%"),
        )
        assert store.learned_count() == 2

        # No metric, a confirmation prompt, or a failure-looking reply: no learning.
        runner._maybe_learn(
            Intent(name="volume_up", args={}, raw="louder please"),
            ActionResult(markdown="Volume is now 80%."),
        )
        runner._maybe_learn(
            Intent(name="shutdown", args={}, raw="shut down"),
            ActionResult(markdown="Shall I shut down?", confirm=True, metric="pending"),
        )
        runner._maybe_learn(
            Intent(name="volume_up", args={}, raw="raise the volume"),
            ActionResult(markdown="That didn't work: no audio device", metric="failed"),
        )
        assert store.learned_count() == 2
    finally:
        store.close()


def test_self_learn_handler_reports_the_real_metric(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        runner = ActionRunner(
            _config(tmp_path),
            store,
            apps=None,  # type: ignore[arg-type]
            answers=None,  # type: ignore[arg-type]
            learning=StubLearning(store),
        )
        result = asyncio.run(
            runner.execute(Intent(name="self_learn", args={}, raw="run your tests"))
        )
        assert result.confirm is False
        assert "Self-training report" in result.markdown
        assert "held-out 50%→100%" in result.metric
    finally:
        store.close()


def test_learning_status_handler_uses_memory(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        runner = ActionRunner(
            _config(tmp_path),
            store,
            apps=None,  # type: ignore[arg-type]
            answers=None,  # type: ignore[arg-type]
            learning=StubLearning(store),
        )
        result = asyncio.run(
            runner.execute(Intent(name="learning_status", args={}, raw="what did you learn"))
        )
        assert result.confirm is False
        assert "What I've learned" in result.markdown
        assert result.metric == "0 learned examples"
    finally:
        store.close()


def test_learning_handler_without_model_is_honest(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        runner = ActionRunner(
            _config(tmp_path),
            store,
            apps=None,  # type: ignore[arg-type]
            answers=None,  # type: ignore[arg-type]
        )
        result = asyncio.run(
            runner.execute(Intent(name="self_learn", args={}, raw="learn from your mistakes"))
        )
        assert "can't train" in result.markdown
        assert result.metric == "learning unavailable"
    finally:
        store.close()
