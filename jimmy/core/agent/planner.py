"""Turns a request into a validated, step-by-step plan using the LLM.

The model is asked for JSON only. Every step is checked against the tool
registry: unknown tools, unknown arguments or malformed JSON are rejected
before anything runs.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .tools import TOOLS, describe_registry
from ..context import ground_system

MAX_STEPS = 6

_SYSTEM = (
    "You plan computer tasks for a Windows assistant. Reply with JSON only, shaped as "
    '{"steps":[{"tool":"<name>","args":{...}}]}. Use only the tools listed. '
    "Use the friendly folder names desktop, downloads or documents where relevant. "
    "If the request is not a file task, reply {\"steps\":[]}.\n\nTools:\n"
)


@dataclass
class Step:
    tool: str
    args: dict


class PlanError(ValueError):
    pass


def _extract_json(raw: str) -> dict:
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        raise PlanError("The planner did not return JSON.")
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise PlanError(f"The planner returned invalid JSON: {exc}") from exc


def validate(data: dict) -> list[Step]:
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list):
        raise PlanError("The plan has no steps list.")
    if len(raw_steps) > MAX_STEPS:
        raise PlanError(f"The plan has more than {MAX_STEPS} steps.")
    steps: list[Step] = []
    for item in raw_steps:
        if not isinstance(item, dict):
            raise PlanError("A plan step is not an object.")
        name = item.get("tool")
        args = item.get("args") or {}
        if name not in TOOLS:
            raise PlanError(f"Unknown tool: {name!r}.")
        if not isinstance(args, dict):
            raise PlanError(f"Arguments for {name} must be an object.")
        allowed = set(TOOLS[name].args)
        unknown = set(args) - allowed
        if unknown:
            raise PlanError(f"{name} does not take: {', '.join(sorted(unknown))}.")
        steps.append(Step(tool=name, args=args))
    return steps


async def make_plan(llm, request: str) -> list[Step]:
    """Ask the model for a plan. `llm` must expose `complete(messages, max_tokens)`."""
    messages = [
        {"role": "system", "content": ground_system(_SYSTEM + describe_registry())},
        {"role": "user", "content": request},
    ]
    raw = await llm.complete(messages, max_tokens=400)
    return validate(_extract_json(raw))
