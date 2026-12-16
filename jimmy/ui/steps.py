"""Compact checklist for multi-step tasks."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout

_SPINNER = ("◐", "◓", "◑", "◒")
_COLORS = {
    "pending": "#A39E96",
    "running": "#2E49D6",
    "done": "#1C1B19",
    "failed": "#B5531C",
}


class StepCard(QFrame):
    """One row per step, updated live by the task runner."""

    def __init__(self, steps: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("StepCard")
        self.setMaximumWidth(380)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)

        self._steps = list(steps)
        self._states = ["pending"] * len(self._steps)
        self._frame = 0
        self._labels: list[QLabel] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(5)
        title = QLabel("Task progress")
        title.setObjectName("CardTitle")
        layout.addWidget(title)
        for text in self._steps:
            label = QLabel()
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            label.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            layout.addWidget(label)
            self._labels.append(label)

        self._timer = QTimer(self)
        self._timer.setInterval(90)
        self._timer.timeout.connect(self._tick)
        self._render()

    def set_state(self, index: int, state: str) -> None:
        if 0 <= index < len(self._states):
            self._states[index] = state
        self._render()

    def stop(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        self._frame = (self._frame + 1) % len(_SPINNER)
        self._render()

    def _render(self) -> None:
        for index, label in enumerate(self._labels):
            state = self._states[index]
            glyph = {
                "done": "✓",
                "failed": "!",
                "running": _SPINNER[self._frame],
            }.get(state, "○")
            label.setText(f"{glyph}  {self._steps[index]}")
            label.setStyleSheet(f"color: {_COLORS.get(state, _COLORS['pending'])};")
        if "running" in self._states and not self._timer.isActive():
            self._timer.start()
        elif "running" not in self._states:
            self._timer.stop()
