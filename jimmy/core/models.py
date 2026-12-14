"""Small shared data objects."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Intent:
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    raw: str = ""
    confidence: float = 1.0
    kind: str = "action"  # action | query | chat | control

    @property
    def is_query(self) -> bool:
        return self.kind == "query"


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""
    content: str = ""

    def as_source(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url, "snippet": self.snippet}


@dataclass
class SearchBundle:
    query: str
    results: list[SearchResult]
    instant: str = ""


@dataclass
class CleanTargetReport:
    key: str
    label: str
    path: str = ""
    files: int = 0
    size: int = 0
    errors: int = 0
    skipped: str = ""


@dataclass
class CleanReport:
    targets: list[CleanTargetReport] = field(default_factory=list)
    recycle_size: int = 0

    @property
    def total_size(self) -> int:
        return sum(t.size for t in self.targets) + self.recycle_size

    @property
    def total_files(self) -> int:
        return sum(t.files for t in self.targets)


@dataclass
class STTResult:
    text: str
    duration: float = 0.0
    latency: float = 0.0
