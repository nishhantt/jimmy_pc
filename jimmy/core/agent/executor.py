"""Runs a validated plan step by step and reports progress.

Safety rule: a destructive step (move, copy, rename) never runs unless the
caller passes confirmed=True. Without confirmation the executor stops at that
step and returns it, so the chat can ask the user first.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .planner import Step
from .tools import TOOLS, ToolResult


@dataclass
class RunReport:
    completed: list[tuple[Step, ToolResult]] = field(default_factory=list)
    pending_confirmation: Step | None = None
    failed: tuple[Step, ToolResult] | None = None

    @property
    def success(self) -> bool:
        return self.failed is None and self.pending_confirmation is None


def describe(step: Step) -> str:
    args = ", ".join(f"{k}={v!r}" for k, v in step.args.items())
    return f"{step.tool}({args})"


def run_plan(
    steps: list[Step],
    confirmed: bool = False,
    on_status: Callable[[str], None] | None = None,
) -> RunReport:
    report = RunReport()
    total = len(steps)
    for index, step in enumerate(steps, start=1):
        tool = TOOLS[step.tool]
        if tool.destructive and not confirmed:
            report.pending_confirmation = step
            if on_status:
                on_status(f"Waiting for your approval: {describe(step)}")
            return report
        if on_status:
            on_status(f"Step {index} of {total}: {step.tool}…")
        try:
            result = tool.run(**step.args)
        except Exception as exc:  # tool bugs must not crash the chat
            result = ToolResult(False, f"Unexpected error: {exc}")
        if not result.ok:
            report.failed = (step, result)
            if on_status:
                on_status(f"Stopped at step {index}: {result.message}")
            return report
        report.completed.append((step, result))
        if on_status:
            on_status(result.message)
    return report
