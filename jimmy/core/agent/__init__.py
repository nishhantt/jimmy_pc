"""Agent layer: plan a request into tool steps, then run them with a safety gate.

Milestone 1 is file-system only. It is not yet wired into the chat pipeline;
see test_agent.py for a standalone check.
"""
from .executor import RunReport, run_plan
from .planner import PlanError, Step, make_plan, validate
from .tools import TOOLS, ToolResult

__all__ = [
    "PlanError", "RunReport", "Step", "ToolResult", "TOOLS",
    "make_plan", "run_plan", "validate",
]
