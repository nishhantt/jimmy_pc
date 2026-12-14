"""Experience memory and the self-training loop.

How it works
------------
1. The deterministic router is always tried first.
2. When it misses a training request, the local model is asked to classify it.
3. The training curriculum acts as the judge: only classifications matching the
   expected intent (and carrying the required arguments) are accepted.
4. Accepted examples are distilled into persistent memory (``learned_intents``
   in the SQLite store), so similar paraphrases route instantly from then on.
5. Accuracy is measured on held-out paraphrases that the teacher never saw, so
   the reported improvement cannot come from memorising the training text.

No files, apps or settings are touched while learning.  The memory stays local.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from .context import ground_system
from .models import Intent
from .router import route
from .store import Store
from .training import (
    HELD_OUT_EXAMPLES,
    INTENT_CATALOG,
    TRAIN_EXAMPLES,
    Example,
)

log = logging.getLogger(__name__)

# Never learn these from a classifier: they are conversational, contextual, or
# destructive and must stay behind the deterministic router / confirmation gate.
NEVER_LEARNED = {
    "ask", "assistant_mute", "assistant_unmute", "chat", "delete_tracked",
    "do_last", "download_subtitle", "help", "logoff", "mic_check", "open_page",
    "quit", "repeat", "restart", "retime_subtitle", "shutdown", "stop",
    "subtitle_info", "thanks", "unsupported", "web_search", "self_learn",
    "learning_status", "powershell",
}

_STOPWORDS = {
    "a", "am", "an", "and", "are", "as", "at", "be", "been", "but", "by",
    "can", "check", "could", "did", "do", "does", "doing", "down", "for",
    "from", "get", "give", "grab", "had", "has", "have", "here", "how", "i",
    "if", "in", "inside", "into", "is", "it", "its", "jot", "just", "kindly",
    "let", "like", "little", "make", "me", "much", "my", "now", "of", "on",
    "or", "out", "please", "put", "quick", "quickly", "right", "send", "some",
    "something", "take", "tell", "that", "the", "then", "there", "this", "to",
    "today", "up", "us", "was", "we", "what", "whats", "whatever", "when",
    "where", "which", "who", "why", "will", "with", "would", "you", "your",
    "bit", "notch",
}

_SYNONYMS = {
    "raise": "increase", "bump": "increase", "boost": "increase",
    "crank": "increase", "higher": "increase",
    "lower": "decrease", "reduce": "decrease", "quieter": "decrease",
    "louder": "increase", "drop": "decrease", "dim": "decrease",
    "darker": "decrease",
    "quiet": "mute", "silence": "mute", "silent": "mute",
    "unmute": "unmute", "unsilence": "unmute",
    "sound": "volume", "audio": "volume",
    "display": "screen", "monitor": "screen", "backlight": "screen",
    "song": "music", "track": "music", "tune": "music",
    "launch": "open",
    "locate": "find",
    "remove": "uninstall", "uninstall": "uninstall",
    "purge": "clean", "clear": "clean",
    "trash": "junk", "garbage": "junk", "rubbish": "junk",
    "snapshot": "screenshot", "screengrab": "screenshot", "capture": "screenshot",
    "computer": "pc", "laptop": "pc", "machine": "pc", "system": "pc",
    "back": "previous",
    "memo": "note", "jot": "note",
    "bright": "brightness", "brighten": "increase", "brighter": "increase",
    "skip": "next", "halt": "stop", "playing": "play", "online": "internet",
    "up": "increase", "down": "decrease",
}


def canonical_tokens(text: str) -> tuple[str, ...]:
    """Lower-case, de-punctuate, canonicalise and de-duplicate content words."""
    raw = (text or "").casefold().replace("'", "").replace("’", "")
    raw = re.sub(r"\bjot\s+down\b", "note", raw)
    raw = re.sub(r"\bput\s+on\b", "play", raw)
    raw = re.sub(r"(\d)([a-z])", r"\1 \2", raw)
    raw = re.sub(r"([a-z])(\d)", r"\1 \2", raw)
    raw = re.sub(r"[^a-z0-9]+", " ", raw)
    tokens: list[str] = []
    for word in raw.split():
        word = _SYNONYMS.get(word, word)
        if word in _STOPWORDS:
            continue
        if (
            len(word) > 3
            and word.endswith("s")
            and not word.endswith("ss")
            and not word.isdigit()
        ):
            word = word[:-1]
        word = _SYNONYMS.get(word, word)
        if word and word not in tokens:
            tokens.append(word)
    return tuple(tokens)


def phrase_score(left: tuple[str, ...], right: tuple[str, ...]) -> float:
    """Similarity in 0..1 tuned for short command phrases."""
    if not left or not right:
        return 0.0
    a, b = set(left), set(right)
    inter = len(a & b)
    if not inter:
        return 0.0
    containment = inter / min(len(a), len(b))
    jaccard = inter / len(a | b)
    sequence = SequenceMatcher(None, " ".join(left), " ".join(right)).ratio()
    return max(containment * 0.92, jaccard, sequence * 0.9)


def _args_compatible(args: dict[str, Any], tokens: set[str]) -> bool:
    """Entity arguments must actually appear in the new request."""
    for value in (args or {}).values():
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float)):
            continue
        if isinstance(value, str) and re.search(r"[A-Za-z]", value):
            wanted = set(canonical_tokens(value))
            if wanted and not wanted <= tokens:
                return False
    return True


def _kind_for(intent: str) -> str:
    if intent in ("time", "date", "weather", "battery_status", "ip_address",
                  "network_status", "health", "volume_query", "brightness_query"):
        return "query"
    return "action"


class IntentMemory:
    """Persistent phrase -> intent memory with paraphrase matching."""

    def __init__(self, store: Store) -> None:
        self.store = store

    def match(self, text: str) -> Intent | None:
        tokens = canonical_tokens(text)
        if not tokens:
            return None
        best: dict | None = None
        best_score = 0.0
        runner_up = 0.0
        for row in self.store.learned_intents():
            intent = str(row.get("intent") or "")
            if not intent or intent in NEVER_LEARNED:
                continue
            stored = canonical_tokens(str(row.get("phrase") or ""))
            if len(stored) == 1 and len(tokens) > 1 and set(stored) != set(tokens):
                # A one-word anchor must not hijack a longer, unrelated request.
                continue
            score = phrase_score(tokens, stored)
            if score <= 0.0:
                continue
            args = row.get("args") if isinstance(row.get("args"), dict) else {}
            if not _args_compatible(args, set(tokens)):
                continue
            if score > best_score:
                if best and best.get("intent") != intent:
                    runner_up = max(runner_up, best_score)
                best, best_score = row, score
            elif score > runner_up and (best is None or best.get("intent") != intent):
                runner_up = score
        if best is None:
            return None
        threshold = 0.8 if best.get("args") else 0.78
        if best_score < threshold or best_score - runner_up < 0.03:
            return None
        try:
            self.store.bump_learned(int(best["id"]))
        except (KeyError, TypeError, ValueError):
            pass
        args = best.get("args") if isinstance(best.get("args"), dict) else {}
        return Intent(
            name=str(best["intent"]),
            args=dict(args),
            raw=text,
            confidence=round(best_score, 2),
            kind=_kind_for(str(best["intent"])),
        )

    def record(self, text: str, intent: Intent, source: str = "runtime") -> bool:
        """Remember a successful real action for future paraphrases."""
        if not text or intent.name in NEVER_LEARNED:
            return False
        return self.store.remember_intent(
            text, intent.name, intent.args, confidence=0.8, source=source
        )


@dataclass
class LearningReport:
    tested: int = 0
    baseline_ok: int = 0
    anchors: int = 0
    learned: int = 0
    rejected: int = 0
    unavailable: int = 0
    skipped: int = 0
    held_total: int = 0
    held_before: int = 0
    held_after: int = 0
    memory_total: int = 0
    duration: float = 0.0
    details: list[str] = field(default_factory=list)

    @property
    def before_pct(self) -> int:
        return round(100 * self.held_before / self.held_total) if self.held_total else 0

    @property
    def after_pct(self) -> int:
        return round(100 * self.held_after / self.held_total) if self.held_total else 0

    @property
    def metric(self) -> str:
        return (
            f"learned {self.learned} · held-out {self.before_pct}%→{self.after_pct}%"
            f" · {self.tested} tests"
        )

    def markdown(self) -> str:
        lines = ["**Self-training report**", ""]
        lines.append(
            f"- Training requests: **{self.tested}** · already handled by rules: "
            f"**{self.baseline_ok}** (kept as {self.anchors} new anchors)"
        )
        lines.append(
            f"- New examples learned from the model: **{self.learned}** · rejected "
            f"by the tests: **{self.rejected}** · model unavailable: **{self.unavailable}**"
        )
        if self.skipped:
            lines.append(f"- Deferred because of the call limit: **{self.skipped}**")
        lines.append(
            f"- Held-out accuracy: **{self.before_pct}% → {self.after_pct}%** "
            f"({self.held_after}/{self.held_total} paraphrases)"
        )
        lines.append(f"- Memory now holds **{self.memory_total}** validated examples")
        lines.append(f"- Time: **{self.duration:.1f}s**")
        if self.details:
            lines.append("")
            for detail in self.details[:8]:
                lines.append(f"- {detail}")
        lines.append("")
        lines.append(
            "*Only model classifications that matched the test label were kept. "
            "No files, apps or settings were touched during training.*"
        )
        return "\n".join(lines)


class LearningService:
    """Runs the model-as-teacher, tests-as-judge training cycle."""

    def __init__(self, store: Store, llm, max_llm_calls: int = 18) -> None:
        self.store = store
        self.llm = llm
        self.max_llm_calls = max_llm_calls
        self.memory = IntentMemory(store)

    # ------------------------------------------------------------------
    async def classify(self, text: str) -> tuple[str, dict[str, Any]] | None:
        if not getattr(self.llm, "available", False):
            return None
        catalog = "\n".join(
            f"- {name}: {desc}"
            + (f" args: {', '.join(args)}" if args else "")
            for name, (desc, args) in INTENT_CATALOG.items()
        )
        messages = [
            {
                "role": "system",
                "content": ground_system(
                    "You are the intent classifier for a Windows desktop assistant. "
                    "Pick exactly one intent from the catalog for the request. "
                    "Reply with one compact JSON object and nothing else, for example "
                    '{"intent":"open_app","args":{"name":"spotify"}}. '
                    "Use {} when no argument is needed."
                ),
            },
            {
                "role": "user",
                "content": (
                    "Catalog:\n"
                    + catalog
                    + "\n\nExamples:\n"
                    + 'Request: "would you kindly bump the volume a notch" -> '
                    + '{"intent":"volume_up","args":{}}\n'
                    + 'Request: "fire up spotify" -> '
                    + '{"intent":"open_app","args":{"name":"spotify"}}\n'
                    + 'Request: "look up python decorators online" -> '
                    + '{"intent":"search_internet","args":{"query":"python decorators"}}\n'
                    + 'Request: "what is the weather like" -> '
                    + '{"intent":"weather","args":{}}\n'
                    + f'\nRequest: "{text}" ->'
                ),
            },
        ]
        try:
            raw = await self.llm.complete(messages, max_tokens=120)
        except Exception as exc:  # noqa: BLE001 - any model failure means no label
            log.warning("classifier failed: %s", exc)
            return None
        payload = self._extract_json(raw)
        if payload is None:
            return None
        name = str(payload.get("intent") or "").strip()
        if name not in INTENT_CATALOG:
            return None
        args = payload.get("args")
        if not isinstance(args, dict):
            args = {}
        clean: dict[str, Any] = {}
        for key, value in list(args.items())[:8]:
            key = str(key)[:40]
            if isinstance(value, str):
                clean[key] = value[:200]
            elif isinstance(value, (int, float, bool)) and not isinstance(value, bool):
                clean[key] = value
        return name, clean

    @staticmethod
    def _extract_json(raw: str) -> dict | None:
        if not raw:
            return None
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(0))
            except json.JSONDecodeError:
                data = None
            if isinstance(data, dict):
                return data
        found = re.search(r'"intent"\s*:\s*"([a-z_]+)"', raw)
        return {"intent": found.group(1), "args": {}} if found else None

    # ------------------------------------------------------------------
    @staticmethod
    def _route_hit(text: str, expected: str) -> bool:
        return route(text).name == expected

    def _considered_hit(self, text: str, expected: str) -> bool:
        if self._route_hit(text, expected):
            return True
        found = self.memory.match(text)
        return bool(found and found.name == expected)

    async def run(
        self,
        train: list[Example] | None = None,
        held_out: list[Example] | None = None,
        max_llm_calls: int | None = None,
    ) -> LearningReport:
        started = time.perf_counter()
        train = train if train is not None else TRAIN_EXAMPLES
        held_out = held_out if held_out is not None else HELD_OUT_EXAMPLES
        limit = max_llm_calls if max_llm_calls is not None else self.max_llm_calls
        report = LearningReport(tested=len(train), held_total=len(held_out))
        report.held_before = sum(
            self._considered_hit(ex.text, ex.intent) for ex in held_out
        )

        calls = 0
        for example in train:
            if self._route_hit(example.text, example.intent):
                report.baseline_ok += 1
                # Rules that already pass the test are trustworthy anchors: keeping
                # them in memory is what lets paraphrases of a known command match.
                routed = route(example.text)
                if self.store.remember_intent(
                    example.text,
                    example.intent,
                    routed.args or example.args,
                    confidence=0.9,
                    source="anchor",
                ):
                    report.anchors += 1
                continue
            if not getattr(self.llm, "available", False):
                report.unavailable += 1
                continue
            if calls >= limit:
                report.skipped += 1
                continue
            calls += 1
            predicted = await self.classify(example.text)
            if predicted is None:
                report.rejected += 1
                report.details.append(
                    f"Rejected `{example.text}` — model returned no usable label."
                )
                continue
            name, args = predicted
            if name != example.intent:
                report.rejected += 1
                report.details.append(
                    f"Rejected `{example.text}` — model said `{name}`, "
                    f"test expects `{example.intent}`."
                )
                continue
            merged = dict(example.args) if example.args else dict(args)
            required = INTENT_CATALOG.get(name, ("", ()))[1]
            if any(not merged.get(key) for key in required):
                report.rejected += 1
                report.details.append(
                    f"Rejected `{example.text}` — missing required arguments."
                )
                continue
            if self.store.remember_intent(
                example.text, name, merged, confidence=0.82, source="teacher"
            ):
                report.learned += 1
            else:
                # Already known: not a new example, but the label was validated.
                report.learned += 0

        report.held_after = sum(
            self._considered_hit(ex.text, ex.intent) for ex in held_out
        )
        report.memory_total = self.store.learned_count()
        report.duration = time.perf_counter() - started
        return report

    # ------------------------------------------------------------------
    def status_markdown(self) -> str:
        rows = self.store.learned_intents(8)
        lines = [
            "**What I've learned**",
            "",
            f"- Validated examples in local memory: **{self.store.learned_count()}**",
        ]
        if rows:
            lines.append("")
            for row in rows[:6]:
                lines.append(f"- “{row['phrase']}” → `{row['intent']}`")
        lines.append("")
        lines.append(
            "*The memory is stored locally in Jimmy's database. It contains no "
            "passwords and no vault contents.*"
        )
        return "\n".join(lines)
