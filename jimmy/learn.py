"""Run Jimmy's self-training cycle from a terminal.

Usage:
    python -m jimmy.learn              # teach from the curriculum, judge on held-out
    python -m jimmy.learn --status     # show what is already in memory
    python -m jimmy.learn --reset      # forget learned examples before training
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from .config import Config
from .core.learning import LearningService
from .core.llm import LLMClient
from .core.store import Store


async def _run(reset: bool, status: bool, max_calls: int) -> int:
    config = Config.load()
    store = Store()
    llm = LLMClient(config)
    try:
        if status:
            _print(LearningService(store, llm).status_markdown())
            return 0
        await llm.detect()
        if not llm.available:
            _print(
                "No local model is reachable, so nothing can be taught. "
                f"({llm.error or 'model unavailable'})"
            )
            return 2
        if reset:
            removed = store.clear_learned()
            _print(f"Forgot {removed} learned examples.")
        service = LearningService(store, llm, max_llm_calls=max_calls)
        report = await service.run()
        _print(report.markdown())
        return 0
    finally:
        await llm.close()
        store.close()


def _print(text: str) -> None:
    try:
        print(text)
    except UnicodeEncodeError:  # pragma: no cover - legacy console fallback
        print(text.encode("ascii", "replace").decode("ascii"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jimmy self-training")
    parser.add_argument("--status", action="store_true", help="show learned memory")
    parser.add_argument("--reset", action="store_true", help="clear memory first")
    parser.add_argument("--max-calls", type=int, default=18, help="model calls per run")
    args = parser.parse_args(argv)
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # pragma: no cover - older consoles
            pass
    return asyncio.run(_run(args.reset, args.status, max(1, args.max_calls)))


if __name__ == "__main__":
    raise SystemExit(main())
