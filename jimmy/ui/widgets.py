"""Porcelain UI components: tabs, workflow, approvals, quick actions and files."""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .icons import icon as make_icon

_ACCENT = "#2E49D6"
_MUTED = "#6D6962"
_FAINT = "#A39E96"
_LINE = "#E2DED7"
_FG = "#1C1B19"
_WARN = "#B5531C"


def repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def icon_label(name: str, color: str = _MUTED, size: int = 16, obj: str = "") -> QLabel:
    label = QLabel()
    if obj:
        label.setObjectName(obj)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setPixmap(make_icon(name, color, size).pixmap(size, size))
    return label


class TabButton(QPushButton):
    def __init__(self, title: str, count: bool = False, dot: bool = False) -> None:
        super().__init__()
        self.setObjectName("Tab")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("TabTitle")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(self.title_label)
        self.count_label: QLabel | None = None
        if count:
            self.count_label = QLabel("")
            self.count_label.setObjectName("TabCount")
            self.count_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.count_label.hide()
            row.addWidget(self.count_label)
        self.dot: QFrame | None = None
        if dot:
            self.dot = QFrame()
            self.dot.setObjectName("TabDot")
            self.dot.setFixedSize(6, 6)
            self.dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            row.addWidget(self.dot)
        self.toggled.connect(self.set_active)

    def sizeHint(self) -> QSize:  # noqa: N802
        base = super().sizeHint()
        hint = self.layout().sizeHint() if self.layout() is not None else QSize()
        return QSize(max(base.width(), hint.width()), max(base.height(), 38))

    def set_active(self, active: bool) -> None:
        color = _FG if active else _MUTED
        self.title_label.setStyleSheet(f"color: {color};")

    def set_count(self, text: str, visible: bool) -> None:
        if self.count_label is not None:
            self.count_label.setText(text)
            self.count_label.setVisible(visible)


class _SwitchIndicator(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(26, 16)
        self._checked = False

    def set_checked(self, checked: bool) -> None:
        self._checked = bool(checked)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(_ACCENT if self._checked else _LINE))
        painter.drawRoundedRect(QRectF(0, 0, 26, 16), 8, 8)
        painter.setBrush(QColor("#FFFFFF" if self._checked else _MUTED))
        x = 12 if self._checked else 2
        painter.drawEllipse(QRectF(x, 2, 12, 12))
        painter.end()


class NotifyToggle(QPushButton):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("NotifyToggle")
        self.setCheckable(True)
        self.setFixedSize(144, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Send one short phone alert when this task finishes")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 10, 0)
        row.setSpacing(8)
        self.bell = icon_label("bell", _MUTED, 16)
        row.addWidget(self.bell)
        self.label = QLabel("Alert phone")
        self.label.setObjectName("NotifyLabel")
        for child in (self.bell, self.label):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(self.label)
        self.switch = _SwitchIndicator()
        self.switch.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(self.switch)
        self.toggled.connect(self._sync)

    def _sync(self, checked: bool) -> None:
        self.switch.set_checked(checked)
        self.label.setStyleSheet(f"color: {_FG if checked else _MUTED};")
        self.bell.setPixmap(
            make_icon("bell", _FG if checked else _MUTED, 16).pixmap(16, 16)
        )


class _WorkflowStep(QWidget):
    def __init__(
        self, title: str, meta: str, state: str, last: bool, first: bool = False
    ) -> None:
        super().__init__()
        self._title = title
        self._meta = meta
        self._state = state
        self._last = last
        self._first = first
        self._prev_done = False
        self._angle = 0
        self.setFixedHeight(37)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 8, 0, 8)
        row.setSpacing(12)
        row.addSpacing(21)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("StepTitle")
        self.title_label.setMinimumWidth(0)
        self.title_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.title_label.setToolTip(title)
        row.addWidget(self.title_label, 1)
        self.meta_label = QLabel(meta)
        self.meta_label.setObjectName("StepMeta")
        self.meta_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        row.addWidget(self.meta_label)
        self._spinner = QTimer(self)
        self._spinner.setInterval(55)
        self._spinner.timeout.connect(self._tick)
        self.set_state(state, meta)

    def set_prev_done(self, done: bool) -> None:
        self._prev_done = bool(done)
        self.update()

    def set_state(self, state: str, meta: str | None = None) -> None:
        self._state = state
        if meta is not None:
            self._meta = meta
            self.meta_label.setText(meta)
        for label in (self.title_label, self.meta_label):
            label.setProperty("state", state)
            repolish(label)
        if state == "active":
            if not self._spinner.isActive():
                self._spinner.start()
        else:
            self._spinner.stop()
        self.update()

    def _tick(self) -> None:
        self._angle = (self._angle + 24) % 360
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy, radius = 10.5, 18.5, 10.5
        line_pen = QPen(QColor(_LINE), 1.5)
        accent_pen = QPen(QColor(46, 73, 214, 140), 1.5)
        if not self._last:
            painter.setPen(accent_pen if self._state == "done" else line_pen)
            painter.drawLine(QPointF(cx, cy + radius), QPointF(cx, self.height()))
        if not self._first:
            painter.setPen(accent_pen if self._prev_done else line_pen)
            painter.drawLine(QPointF(cx, 0), QPointF(cx, cy - radius))
        rect = QRectF(cx - radius, cy - radius, 21, 21)
        painter.setPen(Qt.PenStyle.NoPen)
        if self._state == "done":
            painter.setBrush(QColor(_ACCENT))
            painter.setPen(QPen(QColor(_ACCENT), 1.5))
            painter.drawEllipse(rect)
            make_icon("check", "#FFFFFF", 12, 2.75).paint(
                painter, QRect(int(cx - 6), int(cy - 6), 12, 12)
            )
        elif self._state == "active":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#D9DBEC"))
            painter.drawEllipse(rect)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(_ACCENT), 1.6))
            painter.drawArc(rect.adjusted(0, 0, 0, 0), -self._angle * 16, 190 * 16)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(_ACCENT))
            painter.drawEllipse(QPointF(cx, cy), 3.5, 3.5)
        else:
            painter.setBrush(QColor("#FFFFFF"))
            pen = QPen(QColor(_LINE), 1.5)
            if self._state == "skip":
                pen.setStyle(Qt.PenStyle.DashLine)
            elif self._state == "failed":
                pen.setColor(QColor(_WARN))
            painter.setPen(pen)
            painter.drawEllipse(rect)
            if self._state == "failed":
                painter.setPen(QColor(_WARN))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "!")
        painter.end()


class WorkflowCard(QFrame):
    progress = Signal(int, int, bool)
    toast = Signal(str)
    rerun = Signal()
    stop_requested = Signal()
    demo_state = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Workflow")
        self._rows: list[_WorkflowStep] = []
        self._states: list[str] = []
        self._titles: list[str] = []
        self._metas: list[str] = []
        self._notify_on = False
        self._demo = False
        self._demo_running = False
        self._demo_active = 0
        self._demo_started = ""
        self._real_running = False
        self._started = ""

        box = QVBoxLayout(self)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 12)
        head.setSpacing(12)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title_label = QLabel("Gaming prep")
        self.title_label.setObjectName("WorkflowTitle")
        self.sub_label = QLabel("Finished · all 5 steps")
        self.sub_label.setObjectName("WorkflowSub")
        titles.addWidget(self.title_label)
        titles.addWidget(self.sub_label)
        head.addLayout(titles, 1)
        self.button = QPushButton("Run again")
        self.button.setObjectName("Soft")
        self.button.setFixedHeight(30)
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self._on_button)
        head.addWidget(self.button, 0, Qt.AlignmentFlag.AlignTop)
        box.addLayout(head)
        self.steps_box = QVBoxLayout()
        self.steps_box.setContentsMargins(0, 0, 0, 0)
        self.steps_box.setSpacing(0)
        box.addLayout(self.steps_box)

        self._timer = QTimer(self)
        self._timer.setInterval(1400)
        self._timer.timeout.connect(self._tick_demo)

    # -- shared ---------------------------------------------------------
    def set_header(self, title: str, sub: str, button: str | None = None) -> None:
        self.title_label.setText(title)
        self.sub_label.setText(sub)
        if button is not None:
            self.button.setText(button)

    def _clear_rows(self) -> None:
        for row in self._rows:
            self.steps_box.removeWidget(row)
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self._rows.clear()

    def _build_rows(self) -> None:
        for index, title in enumerate(self._titles):
            row = _WorkflowStep(
                title,
                self._metas[index],
                self._states[index],
                index == len(self._titles) - 1,
                index == 0,
            )
            if index > 0:
                row.set_prev_done(self._states[index - 1] == "done")
            self._rows.append(row)
            self.steps_box.addWidget(row)

    def _sync_connectors(self) -> None:
        for index, row in enumerate(self._rows):
            row.set_prev_done(index > 0 and self._states[index - 1] == "done")

    def load(
        self,
        title: str,
        sub: str,
        steps: list[tuple[str, str, str]],
        button: str,
        demo: bool = False,
    ) -> None:
        self._timer.stop()
        self._real_running = False
        self._demo_running = False
        self._demo = demo
        self._clear_rows()
        self._titles = [s[0] for s in steps]
        self._metas = [s[1] for s in steps]
        self._states = [s[2] for s in steps]
        self._build_rows()
        self.set_header(title, sub, button)

    def set_notify_state(self, enabled: bool) -> None:
        self._notify_on = bool(enabled)
        if not self._titles:
            return
        alert = len(self._titles) - 1
        if self._titles[alert] == "Alert phone" and self._states[alert] == "pending":
            self._metas[alert] = "On" if self._notify_on else "Off"
            self._rows[alert].set_state("pending", self._metas[alert])

    # -- demo workflow --------------------------------------------------
    def load_demo(self) -> None:
        self.load(
            "Gaming prep",
            "Finished · all 5 steps",
            [
                ("Clear temp files", "2.4 GB freed", "done"),
                ("Close background apps", "7 closed", "done"),
                ("Turn on Game Mode", "High performance", "done"),
                ("Launch GTA V", "Opened", "done"),
                ("Alert phone", "Skipped", "skip"),
            ],
            "Run again",
            demo=True,
        )

    def _on_button(self) -> None:
        if self._demo:
            if self._demo_running:
                self._stop_demo()
            else:
                self._start_demo()
            return
        if self._real_running:
            self._real_running = False
            self.set_header(self.title_label.text(), "Stopped", "Run again")
            self.stop_requested.emit()
            return
        self.rerun.emit()

    def _start_demo(self) -> None:
        if not self._titles:
            return
        self._demo_running = True
        self._demo_active = 0
        self._demo_started = time.strftime("%H:%M")
        self._render_demo()
        self._timer.start()
        self.demo_state.emit(True)

    def _stop_demo(self) -> None:
        self._timer.stop()
        self._demo_running = False
        self._render_demo()
        self.toast.emit("Stopped")
        self.demo_state.emit(False)

    def _tick_demo(self) -> None:
        self._demo_active += 1
        if self._demo_active >= len(self._titles):
            self._timer.stop()
            self._demo_running = False
            self._render_demo()
            self.demo_state.emit(False)
            self.toast.emit(
                "Done. Alert sent to your phone"
                if self._notify_on
                else "Gaming prep is done"
            )
            return
        self._render_demo()

    def _render_demo(self) -> None:
        n = len(self._titles)
        finished = self._demo_active >= n
        for i, row in enumerate(self._rows):
            alert = self._titles[i] == "Alert phone"
            if i < self._demo_active:
                state = "skip" if alert and not self._notify_on else "done"
                meta = "Sent" if alert and self._notify_on else ("Skipped" if alert else self._metas[i])
            elif i == self._demo_active and self._demo_running:
                state = "active"
                meta = {
                    0: "Scanning…",
                    1: "Closing…",
                    2: "Applying power plan",
                    3: "Starting launcher",
                    4: "Sending",
                }.get(i, "Working…")
            else:
                state = "pending"
                meta = ("On" if self._notify_on else "Off") if alert else ""
            self._states[i] = state
            row.set_state(state, meta)
        self._sync_connectors()
        done = min(self._demo_active, n) if (self._demo_running or finished) else self._demo_active
        if finished:
            self.set_header("Gaming prep", f"Finished · all {n} steps", "Run again")
        elif self._demo_running:
            self.set_header(
                "Gaming prep",
                f"Step {self._demo_active + 1} of {n} · started {self._demo_started}",
                "Stop",
            )
        else:
            self.set_header(
                "Gaming prep",
                f"Stopped at step {min(self._demo_active + 1, n)} of {n}",
                "Run again",
            )
        self.progress.emit(done, n, self._demo_running)

    # -- real task workflow ---------------------------------------------
    def start_real(self, title: str, steps: list[str]) -> None:
        self._timer.stop()
        self._demo = False
        self._demo_running = False
        self._real_running = True
        self._started = time.strftime("%H:%M")
        self._clear_rows()
        self._titles = list(steps)
        self._metas = [""] * len(steps)
        self._states = ["pending"] * len(steps)
        self._build_rows()
        self.set_header(
            title,
            f"Starting · 0 of {len(steps)} steps",
            "Stop",
        )
        self.progress.emit(0, len(steps), True)

    def update_real_step(self, index: int, state: str) -> None:
        if not (0 <= index < len(self._rows)):
            return
        meta = {
            "running": "Working…",
            "done": "Done",
            "failed": "Failed",
            "pending": "Waiting",
            "skip": "Skipped",
            "stopped": "Stopped",
        }.get(state, "")
        self._states[index] = state
        self._metas[index] = meta
        self._rows[index].set_state(state, meta)
        self._sync_connectors()
        n = len(self._rows)
        done = sum(1 for s in self._states if s in ("done", "skip"))
        self.set_header(
            self.title_label.text(),
            f"Step {min(index + 1, n)} of {n} · started {self._started}",
            "Stop",
        )
        self.progress.emit(done, n, True)

    def finish_real(self) -> None:
        if not self._rows:
            return
        self._real_running = False
        n = len(self._rows)
        for i, state in enumerate(list(self._states)):
            if state in ("running", "active"):
                self._states[i] = "done"
                self._metas[i] = "Done"
                self._rows[i].set_state("done", "Done")
        self._sync_connectors()
        states = self._states
        done = sum(1 for s in states if s in ("done", "skip"))
        if "failed" in states:
            index = states.index("failed")
            sub = f"Stopped · step {index + 1} failed"
        elif "pending" in states:
            sub = f"Waiting for approval · {done} of {n} done"
        else:
            sub = f"Finished · all {n} steps"
        self.set_header(self.title_label.text(), sub, "Run again")
        self.progress.emit(done, n, False)
        self.demo_state.emit(False)

    def has_real_steps(self) -> bool:
        return bool(self._rows) and not self._demo


class _QuickIcon(QWidget):
    def __init__(self, name: str) -> None:
        super().__init__()
        self._name = name
        self._state = "idle"
        self._angle = 0
        self.setFixedSize(30, 30)
        self._timer = QTimer(self)
        self._timer.setInterval(55)
        self._timer.timeout.connect(self._tick)

    def set_state(self, state: str) -> None:
        self._state = state
        if state == "busy":
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._angle = (self._angle + 28) % 360
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0, 0, 30, 30)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(_ACCENT if self._state == "ok" else "#F5F3EF"))
        painter.drawRoundedRect(rect, 9, 9)
        if self._state == "busy":
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(_ACCENT), 1.6))
            painter.drawArc(rect.adjusted(8, 8, -8, -8), -self._angle * 16, 120 * 16)
        else:
            color = "#FFFFFF" if self._state == "ok" else _FG
            make_icon(self._name, color, 16).paint(
                painter, QRect(7, 7, 16, 16)
            )
        painter.end()


class QuickActionCard(QPushButton):
    def __init__(self, name: str, hint: str, icon_name: str) -> None:
        super().__init__()
        self.setObjectName("QuickAction")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(104)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._state = "idle"
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 12, 12, 12)
        box.setSpacing(0)
        self.icon_box = _QuickIcon(icon_name)
        box.addWidget(self.icon_box, 0, Qt.AlignmentFlag.AlignLeft)
        box.addSpacing(14)
        self.name_label = QLabel(name)
        self.name_label.setObjectName("QuickName")
        self.hint_label = QLabel(hint)
        self.hint_label.setObjectName("QuickHint")
        for child in (self.name_label, self.hint_label):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            child.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            box.addWidget(child)
        box.addStretch(1)

    def set_state(self, state: str) -> None:
        self._state = state
        self.icon_box.set_state(state)

    def is_busy(self) -> bool:
        return self._state == "busy"


class ApprovalCard(QFrame):
    decided = Signal(bool)

    def __init__(
        self,
        hint: str,
        sub: str = "Needs your approval · Allow once to continue",
        command: str = "",
    ) -> None:
        super().__init__()
        self.setObjectName("Approval")
        self.setMaximumWidth(399)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(14, 14, 14, 12)
        top.setSpacing(12)
        badge = QLabel()
        badge.setObjectName("ApprovalIcon")
        badge.setFixedSize(30, 30)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setPixmap(make_icon("shield", "#FFFFFF", 16).pixmap(16, 16))
        top.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        self.title_label = QLabel(hint or "Are you sure?")
        self.title_label.setObjectName("ApprovalTitle")
        self.title_label.setWordWrap(True)
        self.sub_label = QLabel(sub)
        self.sub_label.setObjectName("ApprovalSub")
        self.sub_label.setWordWrap(True)
        text_box.addWidget(self.title_label)
        text_box.addWidget(self.sub_label)
        self.cmd_label: QLabel | None = None
        if command:
            self.cmd_label = QLabel(command)
            self.cmd_label.setObjectName("ApprovalCmd")
            self.cmd_label.setWordWrap(False)
            text_box.addSpacing(6)
            text_box.addWidget(self.cmd_label)
        top.addLayout(text_box, 1)
        box.addLayout(top)
        actions = QHBoxLayout()
        actions.setContentsMargins(14, 0, 14, 14)
        actions.setSpacing(8)
        self.deny_button = QPushButton("Deny")
        self.deny_button.setObjectName("Quiet")
        self.deny_button.setFixedHeight(34)
        self.deny_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.deny_button.clicked.connect(lambda: self.decided.emit(False))
        actions.addWidget(self.deny_button, 1)
        self.allow_button = QPushButton("Allow once")
        self.allow_button.setObjectName("Danger")
        self.allow_button.setFixedHeight(34)
        self.allow_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.allow_button.clicked.connect(lambda: self.decided.emit(True))
        actions.addWidget(self.allow_button, 1)
        box.addLayout(actions)


class TypingIndicator(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Typing")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(13, 11, 13, 11)
        row.setSpacing(4)
        self._dots: list[QLabel] = []
        for _ in range(3):
            dot = QLabel()
            dot.setObjectName("TypingDot")
            dot.setFixedSize(5, 5)
            row.addWidget(dot)
            self._dots.append(dot)
        self._phase = 0
        self._timer = QTimer(self)
        self._timer.setInterval(330)
        self._timer.timeout.connect(self._tick)
        self._tick()
        self._timer.start()

    def _tick(self) -> None:
        for index, dot in enumerate(self._dots):
            alpha = 255 if index == self._phase % 3 else 70
            dot.setStyleSheet(
                f"background-color: rgba(109, 105, 98, {alpha}); border-radius: 2px;"
            )
        self._phase += 1

    def stop(self) -> None:
        self._timer.stop()


class _ProgressBar(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(2)
        self._value = 0

    def set_progress(self, value: int) -> None:
        self._value = max(0, min(100, int(value)))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(_LINE))
        painter.drawRoundedRect(QRectF(0, 0, self.width(), 2), 1, 1)
        if self._value > 0:
            painter.setBrush(QColor(_ACCENT))
            painter.drawRoundedRect(
                QRectF(0, 0, self.width() * self._value / 100.0, 2), 1, 1
            )
        painter.end()


class SentFileRow(QFrame):
    def __init__(self, name: str, size_text: str, type_icon: str) -> None:
        super().__init__()
        self.setObjectName("FileRow")
        self.setMinimumHeight(52)
        self._name = name
        self._size_text = size_text
        self._delivered = False
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 10, 10)
        row.setSpacing(11)
        badge = QLabel()
        badge.setObjectName("FileType")
        badge.setFixedSize(32, 32)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setPixmap(make_icon(type_icon, _MUTED, 16).pixmap(16, 16))
        row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        info = QVBoxLayout()
        info.setSpacing(2)
        name_label = QLabel(name)
        name_label.setObjectName("FileName")
        name_label.setMinimumWidth(0)
        name_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        name_label.setToolTip(name)
        self.sub_label = QLabel(f"{size_text} · Waiting")
        self.sub_label.setObjectName("FileSub")
        info.addWidget(name_label)
        info.addWidget(self.sub_label)
        self.progress = _ProgressBar()
        self.progress.hide()
        info.addSpacing(4)
        info.addWidget(self.progress)
        row.addLayout(info, 1)
        self.marker = QLabel()
        self.marker.setFixedSize(18, 18)
        self.marker.hide()
        row.addWidget(self.marker, 0, Qt.AlignmentFlag.AlignVCenter)
        self._state = "sending"

    def set_progress(self, value: int) -> None:
        if self._delivered or self._state != "sending":
            return
        self.progress.show()
        self.progress.set_progress(value)
        self.sub_label.setText(f"{self._size_text} · {int(value)}%")
        self.marker.hide()

    def set_delivered(self) -> None:
        self._state = "delivered"
        self._delivered = True
        self.progress.hide()
        self.sub_label.setText(f"{self._size_text} · Delivered")
        self.marker.setPixmap(make_icon("check", _ACCENT, 16, 2.2).pixmap(16, 16))
        self.marker.show()

    def set_error(self, message: str) -> None:
        self._state = "error"
        self.progress.hide()
        self.sub_label.setText(f"{self._size_text} · {message}")
        self.marker.setPixmap(make_icon("x", _WARN, 14, 2.2).pixmap(14, 14))
        self.marker.show()


class IncomingFileRow(QFrame):
    def __init__(
        self,
        name: str,
        sub: str,
        type_icon: str,
        on_open,
        on_folder,
    ) -> None:
        super().__init__()
        self.setObjectName("FileRow")
        self.setFixedHeight(52)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 10, 10)
        row.setSpacing(11)
        badge = QLabel()
        badge.setObjectName("FileType")
        badge.setFixedSize(32, 32)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setPixmap(make_icon(type_icon, _MUTED, 16).pixmap(16, 16))
        row.addWidget(badge)
        info = QVBoxLayout()
        info.setSpacing(2)
        name_label = QLabel(name)
        name_label.setObjectName("FileName")
        name_label.setMinimumWidth(0)
        name_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        name_label.setToolTip(name)
        sub_label = QLabel(sub)
        sub_label.setObjectName("FileSub")
        info.addWidget(name_label)
        info.addWidget(sub_label)
        row.addLayout(info, 1)
        actions = QHBoxLayout()
        actions.setSpacing(2)
        open_btn = QPushButton()
        open_btn.setObjectName("FileAction")
        open_btn.setFixedSize(28, 28)
        open_btn.setIcon(make_icon("arrow-up-right", _MUTED, 16))
        open_btn.setIconSize(QSize(16, 16))
        open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_btn.setToolTip("Open")
        open_btn.clicked.connect(on_open)
        actions.addWidget(open_btn)
        folder_btn = QPushButton()
        folder_btn.setObjectName("FileAction")
        folder_btn.setFixedSize(28, 28)
        folder_btn.setIcon(make_icon("folder", _MUTED, 16))
        folder_btn.setIconSize(QSize(16, 16))
        folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        folder_btn.setToolTip("Show in folder")
        folder_btn.clicked.connect(on_folder)
        actions.addWidget(folder_btn)
        row.addLayout(actions)


class DropZone(QFrame):
    files_dropped = Signal(list)
    browse = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 14, 14, 14)
        row.setSpacing(12)
        badge = QLabel()
        badge.setFixedSize(34, 34)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet("background: #FFFFFF; border-radius: 10px;")
        badge.setPixmap(make_icon("upload", _FG, 16).pixmap(16, 16))
        row.addWidget(badge)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        title = QLabel("Send to phone")
        title.setObjectName("DropTitle")
        sub = QLabel("Drop files here or browse")
        sub.setObjectName("DropSub")
        texts.addWidget(title)
        texts.addWidget(sub)
        row.addLayout(texts, 1)
        self.browse_button = QPushButton("Browse")
        self.browse_button.setObjectName("Primary")
        self.browse_button.setFixedHeight(30)
        self.browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_button.clicked.connect(self.browse.emit)
        row.addWidget(self.browse_button)
        for child in (badge, title, sub):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def _set_over(self, over: bool) -> None:
        self.setProperty("over", bool(over))
        repolish(self)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._set_over(True)

    def dragLeaveEvent(self, _event) -> None:  # noqa: N802
        self._set_over(False)

    def dropEvent(self, event) -> None:  # noqa: N802
        self._set_over(False)
        paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile() and url.toLocalFile()
        ]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.browse.emit()
        super().mouseReleaseEvent(event)


class Toast(QFrame):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 9, 14, 9)
        row.setSpacing(8)
        row.addWidget(icon_label("check", "#F5F3EF", 14))
        self.label = QLabel("")
        self.label.setObjectName("ToastText")
        row.addWidget(self.label)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(2200)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def show_message(self, message: str) -> None:
        self.label.setText(message)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start()

    def reposition(self) -> None:
        host = self.parentWidget()
        if host is None:
            return
        width = max(self.sizeHint().width(), self.width())
        height = max(self.sizeHint().height(), self.height())
        x = max(0, (host.width() - width) // 2)
        y = max(0, host.height() - 96 - height)
        self.setGeometry(x, y, width, height)
