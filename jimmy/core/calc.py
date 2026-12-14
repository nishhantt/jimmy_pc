"""Tiny, safe arithmetic evaluator for offline math questions.

Only numbers and basic operators are accepted.  Everything is parsed with
:mod:`ast` and evaluated node by node, so no code from the user is ever run.
"""
from __future__ import annotations

import ast
import operator
import re

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}

_PREFIX = re.compile(
    r"^(?:what(?:'s| is)|whats|calculate|compute|evaluate|solve|how much is|"
    r"what does)\s+",
    re.IGNORECASE,
)

_WORD_OPS = [
    (re.compile(r"\bsquared\b", re.I), "**2"),
    (re.compile(r"\bcubed\b", re.I), "**3"),
    (re.compile(r"\bto\s+the\s+power\s+of\b|\braised\s+to\b|\bpower\b", re.I), "**"),
    (re.compile(r"\bmultiplied\s+by\b|\btimes\b|\bmultiply\s+by\b", re.I), "*"),
    (re.compile(r"\bdivided\s+by\b|\bdivide\s+by\b|\bover\b", re.I), "/"),
    (re.compile(r"\bplus\b|\badd\b|\band\b", re.I), "+"),
    (re.compile(r"\bminus\b|\bsubtract\b|\bless\b", re.I), "-"),
    (re.compile(r"\bmodulo\b|\bmod\b", re.I), "%"),
]

_PERCENT_OF = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(\d+(?:\.\d+)?)", re.I
)


def _clean(text: str) -> str:
    value = text.strip().lower().rstrip("?.!")
    value = _PREFIX.sub("", value)
    value = _PERCENT_OF.sub(r"(\1/100)*\2", value)
    for pattern, replacement in _WORD_OPS:
        value = pattern.sub(replacement, value)
    value = value.replace("×", "*").replace("÷", "/").replace("^", "**")
    # "2 x 3" but keep names/prefixes out; anything non-numeric is rejected later.
    value = re.sub(r"(?<=\d)\s*x\s*(?=\d)", "*", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value


def _evaluate(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError("not a number")
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return _BINARY[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_evaluate(node.operand))
    raise ValueError("unsupported expression")


def looks_like_math(text: str) -> str | None:
    """Return a cleaned expression when ``text`` is a simple calculation."""
    cleaned = _clean(text)
    if not cleaned or not re.search(r"\d", cleaned):
        return None
    if not re.search(r"[+\-*/%]|\*\*", cleaned):
        return None
    if re.search(r"[^0-9+\-*/%().\s]", cleaned):
        return None
    # Reject operator-only / unbalanced fragments early; calculate() verifies.
    try:
        tree = ast.parse(cleaned, mode="eval")
        _evaluate(tree)
    except Exception:
        return None
    return cleaned


def format_number(value: float) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, float):
        rounded = round(value, 10)
        if rounded == int(rounded):
            return str(int(rounded))
        return f"{rounded:.10f}".rstrip("0").rstrip(".")
    return str(value)


def calculate(expression: str) -> str | None:
    """Evaluate ``expression`` and return a display string, or None on error."""
    cleaned = _clean(expression)
    if not cleaned or re.search(r"[^0-9+\-*/%().\s]", cleaned):
        return None
    try:
        tree = ast.parse(cleaned, mode="eval")
        return format_number(_evaluate(tree))
    except Exception:
        return None
