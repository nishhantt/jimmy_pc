"""The Siri-like orb: soft, animated blobs that react to voice and state."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QRadialGradient
from PySide6.QtWidgets import QWidget

_STATE_SPEED = {
    "idle": 0.75,
    "listening": 2.4,
    "transcribing": 1.7,
    "thinking": 1.9,
    "answering": 2.2,
    "speaking": 2.6,
    "error": 0.9,
}

_PALETTES = {
    "idle": ("#3EC9E8", "#5C6CFF", "#B85CFF"),
    "listening": ("#4FF0D0", "#54C8FF", "#6C8CFF"),
    "transcribing": ("#5AC8FF", "#7C9CFF", "#C77CFF"),
    "thinking": ("#7C9CFF", "#B56CFF", "#FF6BD6"),
    "answering": ("#58E6FF", "#6C8CFF", "#FF6BD6"),
    "speaking": ("#FF9E5C", "#FF6BD6", "#8B6CFF"),
    "error": ("#FF7A7A", "#FF5C8B", "#B45CFF"),
}


class Orb(QWidget):
    def __init__(self, parent: QWidget | None = None, diameter: int = 120) -> None:
        super().__init__(parent)
        self._phase = 0.0
        self._level = 0.0
        self._state = "idle"
        self.setFixedSize(diameter, diameter)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # ------------------------------------------------------------------
    def set_state(self, state: str) -> None:
        if state not in _PALETTES:
            state = "idle"
        self._state = state
        self.update()

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, float(level)))

    def set_diameter(self, diameter: int) -> None:
        self.setFixedSize(diameter, diameter)

    # ------------------------------------------------------------------
    def _tick(self) -> None:
        speed = _STATE_SPEED.get(self._state, 1.0)
        self._phase += 0.033 * speed
        if self._state != "listening" and self._state != "speaking":
            self._level *= 0.965
        self.update()

    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())
        center = rect.center()
        radius = min(rect.width(), rect.height()) / 2.0
        palette = _PALETTES.get(self._state, _PALETTES["idle"])

        breath = 0.94 + 0.035 * math.sin(self._phase * 1.25)
        if self._state in ("listening", "speaking"):
            breath += self._level * 0.20
        core = radius * breath

        # Outer glow
        glow = QRadialGradient(center, core * 1.35)
        base = QColor(palette[1])
        glow.setColorAt(0.0, QColor(base.red(), base.green(), base.blue(), 90))
        glow.setColorAt(0.55, QColor(base.red(), base.green(), base.blue(), 28))
        glow.setColorAt(1.0, QColor(base.red(), base.green(), base.blue(), 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(center, core * 1.35, core * 1.35)

        # Three drifting colour blobs
        for index, hex_colour in enumerate(palette):
            angle = self._phase * (0.9 + index * 0.23) + index * 2.094
            wobble = 0.14 + 0.05 * math.sin(self._phase * 1.7 + index)
            offset = QPointF(
                center.x() + math.cos(angle) * core * wobble,
                center.y() + math.sin(angle * 1.13) * core * wobble,
            )
            blob_radius = core * (0.80 + 0.10 * math.sin(self._phase * 1.3 + index))
            colour = QColor(hex_colour)
            gradient = QRadialGradient(offset, blob_radius)
            alpha = 190 if self._state != "idle" else 165
            gradient.setColorAt(0.0, QColor(colour.red(), colour.green(), colour.blue(), alpha))
            gradient.setColorAt(0.55, QColor(colour.red(), colour.green(), colour.blue(), int(alpha * 0.55)))
            gradient.setColorAt(1.0, QColor(colour.red(), colour.green(), colour.blue(), 0))
            painter.setBrush(gradient)
            painter.drawEllipse(offset, blob_radius, blob_radius)

        # Bright core highlight
        highlight = QRadialGradient(
            QPointF(center.x() - core * 0.22, center.y() - core * 0.28), core * 0.5
        )
        highlight.setColorAt(0.0, QColor(255, 255, 255, 150))
        highlight.setColorAt(0.45, QColor(255, 255, 255, 36))
        highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(highlight)
        painter.drawEllipse(center, core * 0.9, core * 0.9)

        # Thin rim
        rim = QColor(255, 255, 255, 46)
        painter.setPen(rim)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, core * 0.99, core * 0.99)
        painter.end()

    # ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            window = self.window()
            signal = getattr(window, "orb_clicked", None)
            if signal is not None:
                signal.emit()
        super().mousePressEvent(event)
