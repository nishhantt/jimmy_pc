"""The main frameless chat window — Porcelain layout and interactions."""
from __future__ import annotations

import ctypes
import html
import logging
import os
import re
import subprocess
import threading
import time
from urllib.parse import urlparse

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .. import paths
from ..config import Config
from .bubble import Bubble
from .icons import icon as make_icon
from .steps import StepCard
from .widgets import (
    ApprovalCard,
    DropZone,
    IncomingFileRow,
    NotifyToggle,
    QuickActionCard,
    SentFileRow,
    TabButton,
    Toast,
    TypingIndicator,
    WorkflowCard,
    icon_label,
    repolish,
)

log = logging.getLogger(__name__)

EXPANDED = QSize(548, 644)
_TABS = {"chat": 0, "tasks": 1, "share": 2}

_STATUS = {
    "idle": "All done",
    "thinking": "Working on it…",
    "answering": "Answering…",
    "error": "Something went wrong",
}
_ACCENT = "#2E49D6"
_MUTED = "#6D6962"
_FAINT = "#A39E96"
_LINE = "#E2DED7"
_FG = "#1C1B19"
_WARN = "#B5531C"

_QUICK_ACTIONS = [
    ("Clean temp", "About 2 GB", "eraser", "clean my pc", "Freed 1.8 GB"),
    ("Game Mode", "GTA V", "gamepad", "enable game mode", "Game Mode is on"),
    ("Incognito", "Chrome", "eye-off", "open incognito", "Incognito window open"),
    ("Flush DNS", "Network", "refresh", "flush dns", "DNS cache flushed"),
    ("Empty bin", "312 MB", "trash", "empty the recycle bin", "Recycle Bin emptied"),
    ("Uninstall", "Pick an app", "package", "", "Tell me which app"),
]


def _raise_to_front(widget: QWidget) -> None:
    """Bring the palette to the foreground from a global hotkey."""
    try:
        hwnd = int(widget.winId())
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        foreground = user32.GetForegroundWindow()
        foreground_thread = (
            user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
        )
        current_thread = kernel32.GetCurrentThreadId()
        attached = False
        if foreground_thread and foreground_thread != current_thread:
            attached = bool(
                user32.AttachThreadInput(foreground_thread, current_thread, True)
            )
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        if attached:
            user32.AttachThreadInput(foreground_thread, current_thread, False)
    except Exception as exc:  # noqa: BLE001 - focus is best effort
        log.debug("Could not force Jimmy to the foreground: %s", exc)


def _telegram_configured() -> bool:
    try:
        from tools import telegram_bridge

        return telegram_bridge.configured()
    except Exception:
        return False


def _type_icon(name: str) -> str:
    lower = name.lower()
    if re.search(r"\.(png|jpe?g|heic|gif|webp)$", lower):
        return "image"
    if re.search(r"\.(mp4|mov|mkv)$", lower):
        return "film"
    if re.search(r"\.(mp3|m4a|wav)$", lower):
        return "audio"
    if re.search(r"\.(zip|rar|7z)$", lower):
        return "archive"
    if re.search(r"\.(xlsx?|csv)$", lower):
        return "sheet"
    return "file"


def _relative_time(mtime: float) -> str:
    diff = max(0.0, time.time() - mtime)
    if diff < 60:
        return "just now"
    if diff < 3600:
        return f"{int(diff // 60)} min ago"
    if diff < 86400:
        return f"{int(diff // 3600)} hr ago"
    if diff < 172800:
        return "Yesterday"
    return time.strftime("%d %b", time.localtime(mtime))


def _pretty_task_title(text: str) -> str:
    clean = " ".join((text or "").strip().split())
    if not clean:
        return "Task"
    lower = clean.lower()
    if "game mode" in lower or "gta" in lower:
        return "Gaming prep"
    if "temp" in lower or "clean" in lower:
        return "Clean temp files"
    if "recycle" in lower or "bin" in lower:
        return "Empty Recycle Bin"
    if "incognito" in lower:
        return "Private window"
    if "uninstall" in lower:
        return "Uninstall app"
    return clean[:34] + ("…" if len(clean) > 34 else "")


class JimmyWindow(QWidget):
    text_submitted = Signal(str)
    confirm_response = Signal(bool)
    quit_requested = Signal()
    config_requested = Signal()
    quick_action = Signal(str)
    task_submitted = Signal(str)
    task_new_requested = Signal()
    notify_toggled = Signal(bool)
    step_event = Signal(int, str)
    phone_text = Signal(str)
    phone_file = Signal(str)
    phone_status_text = Signal(str)
    file_status_text = Signal(str)
    send_done = Signal(str, bool, str)

    def __init__(self, config: Config) -> None:
        super().__init__()
        self.config = config
        self._state = "idle"
        self._confirm_active = False
        self._sources_html = ""
        self._stream_bubble: Bubble | None = None
        self._typing: TypingIndicator | None = None
        self._approval: ApprovalCard | None = None
        self._quitting = False
        self._tray_notice_shown = False
        self._auto_scroll = True
        self._width_sync_pending = False
        self._tabs: dict[str, TabButton] = {}
        self._step_card: StepCard | None = None
        self._workflow_active = False
        self._last_task_command = ""
        self._next_workflow_title = ""
        self._status_from_demo = False
        self.task_session_id: int | None = None
        self.task_messages: list[dict[str, str]] = []
        self._sent_timers: dict[str, QTimer] = {}
        self._send_rows_by_path: dict[str, SentFileRow] = {}
        self._last_phone_text = ""

        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
        if config.get("ui.always_on_top", True):
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("Jimmy")
        self.setStyleSheet("")

        self._build_ui()
        self.step_event.connect(self.update_step)
        self.send_done.connect(self._on_send_done)
        self._build_tray()

        self.setFixedSize(EXPANDED)
        self._place(EXPANDED)
        self.set_state("idle")

        for sequence, tab in (
            ("Ctrl+1", "chat"),
            ("Ctrl+2", "tasks"),
            ("Ctrl+3", "share"),
        ):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda t=tab: self._select(t))
        escape = QShortcut(QKeySequence("Esc"), self)
        escape.setContext(Qt.ShortcutContext.WindowShortcut)
        escape.activated.connect(self.hide_chat)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 22)
        outer.setSpacing(0)

        self.panel = QFrame()
        self.panel.setObjectName("Panel")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(48)
        shadow.setOffset(0, 14)
        shadow.setColor(QColor(0, 0, 0, 105))
        self.panel.setGraphicsEffect(shadow)
        outer.addWidget(self.panel)

        self.panel_layout = QVBoxLayout(self.panel)
        self.panel_layout.setContentsMargins(0, 0, 0, 0)
        self.panel_layout.setSpacing(0)

        self.expanded_widget = QWidget()
        expanded = QVBoxLayout(self.expanded_widget)
        expanded.setContentsMargins(0, 0, 0, 0)
        expanded.setSpacing(0)
        self.panel_layout.addWidget(self.expanded_widget, 1)
        self._build_header(expanded)
        self._build_tabs(expanded)

        self.stack = QStackedWidget()
        expanded.addWidget(self.stack, 1)
        self.stack.addWidget(self._build_chat_page())
        self.stack.addWidget(self._build_tasks_page())
        self.stack.addWidget(self._build_files_page())

        # Hidden compatibility widgets kept for older callers/tests.
        self.confirm_frame = QFrame(self.panel)
        self.confirm_frame.setObjectName("Confirm")
        self.confirm_frame.hide()
        self.confirm_label = QLabel(self.confirm_frame)
        self.confirm_label.setObjectName("ConfirmText")
        self.confirm_no = QPushButton("Deny")
        self.confirm_yes = QPushButton("Allow once")

        self.expanded_widget.layout().addWidget(self._build_composer())

        self.toast = Toast(self.panel)
        self._select("chat")

    def _build_header(self, expanded: QVBoxLayout) -> None:
        header = QWidget()
        top = QHBoxLayout(header)
        top.setContentsMargins(18, 18, 16, 14)
        top.setSpacing(12)
        mark = QLabel("J")
        mark.setObjectName("Mark")
        mark.setFixedSize(34, 34)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(mark)
        ident = QVBoxLayout()
        ident.setSpacing(1)
        name_label = QLabel("Jimmy")
        name_label.setObjectName("Name")
        ident.addWidget(name_label)
        status_row = QHBoxLayout()
        status_row.setSpacing(7)
        self.pulse = QLabel()
        self.pulse.setFixedSize(6, 6)
        self.pulse.setStyleSheet(f"background: {_ACCENT}; border-radius: 3px;")
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(700)
        self._pulse_timer.timeout.connect(self._tick_pulse)
        self._pulse_dim = False
        status_row.addWidget(self.pulse)
        self.status_label = QLabel("All done")
        self.status_label.setObjectName("Status")
        status_row.addWidget(self.status_label, 1)
        ident.addLayout(status_row)
        top.addLayout(ident, 1)

        self.pin_button = QPushButton()
        self.pin_button.setObjectName("IconBtn")
        self.pin_button.setFixedSize(30, 30)
        self.pin_button.setCheckable(True)
        self.pin_button.setChecked(
            bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        )
        self.pin_button.setIcon(make_icon("pin", _MUTED, 16))
        self.pin_button.setIconSize(QSize(16, 16))
        self.pin_button.setToolTip("Pin on top")
        self.pin_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_button.clicked.connect(self._toggle_pin)
        top.addWidget(self.pin_button)

        self.hide_button = QPushButton()
        self.hide_button.setObjectName("IconBtn")
        self.hide_button.setFixedSize(30, 30)
        self.hide_button.setIcon(make_icon("x", _MUTED, 16))
        self.hide_button.setIconSize(QSize(16, 16))
        self.hide_button.setToolTip("Hide Jimmy · Esc")
        self.hide_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide_button.clicked.connect(self.hide_chat)
        top.addWidget(self.hide_button)
        expanded.addWidget(header)

    def _build_tabs(self, expanded: QVBoxLayout) -> None:
        row_widget = QWidget()
        tab_row = QHBoxLayout(row_widget)
        tab_row.setContentsMargins(18, 0, 18, 0)
        tab_row.setSpacing(22)
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        specs = (
            ("chat", "Chat", False, False),
            ("tasks", "Tasks", True, False),
            ("share", "Files", False, True),
        )
        for key, title, count, dot in specs:
            tab = TabButton(title, count=count, dot=dot)
            tab.clicked.connect(lambda _checked=False, k=key: self._select(k))
            self._tab_group.addButton(tab)
            self._tabs[key] = tab
            tab_row.addWidget(tab)
        tab_row.addStretch(1)
        expanded.addWidget(row_widget)
        tab_line = QFrame()
        tab_line.setObjectName("Divider")
        tab_line.setFixedHeight(1)
        expanded.addWidget(tab_line)
        self._files_dot = self._tabs["share"].dot

    def _build_composer(self) -> QWidget:
        composer = QFrame()
        composer.setObjectName("Composer")
        box = QVBoxLayout(composer)
        box.setContentsMargins(14, 12, 14, 14)
        box.setSpacing(0)
        self.composer_row = QFrame()
        self.composer_row.setObjectName("ComposerRow")
        row = QHBoxLayout(self.composer_row)
        row.setContentsMargins(14, 5, 5, 5)
        row.setSpacing(8)
        self.input = QLineEdit()
        self.input.setObjectName("Prompt")
        self.input.setPlaceholderText("Ask Jimmy to do something")
        self.input.setFixedHeight(34)
        self.input.returnPressed.connect(self._submit)
        self.input.textChanged.connect(self._on_input_changed)
        self.input.installEventFilter(self)
        row.addWidget(self.input, 1)
        self.notify_button = NotifyToggle()
        self.notify_button.toggled.connect(self._on_notify_toggled)
        row.addWidget(self.notify_button)
        self.send_button = QPushButton()
        self.send_button.setObjectName("Send")
        self.send_button.setFixedSize(34, 34)
        self.send_button.setIcon(make_icon("arrow-up", "#FFFFFF", 16, 2.0))
        self.send_button.setIconSize(QSize(16, 16))
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.setToolTip("Send")
        self.send_button.setEnabled(False)
        self.send_button.clicked.connect(self._submit)
        row.addWidget(self.send_button)
        box.addWidget(self.composer_row)
        self.hint_label = QLabel("Phone alerts are off")
        self.hint_label.setObjectName("HintLine")
        self.hint_label.setContentsMargins(4, 8, 0, 0)
        box.addWidget(self.hint_label)
        self._status_hint = ""
        return composer

    def _build_chat_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.chat_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.chat_container = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_container)
        self.chat_layout.setContentsMargins(18, 16, 14, 16)
        self.chat_layout.setSpacing(14)
        self.chat_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinAndMaxSize)
        self._day_label = QLabel(time.strftime("Today, %H:%M"))
        self._day_label.setObjectName("Day")
        self._day_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.chat_layout.addWidget(
            self._day_label, 0, Qt.AlignmentFlag.AlignHCenter
        )
        self.chat_layout.addStretch(1)
        self.chat_scroll.setWidget(self.chat_container)
        bar = self.chat_scroll.verticalScrollBar()
        bar.rangeChanged.connect(self._on_scroll_range_changed)
        bar.valueChanged.connect(self._on_scroll_value_changed)
        layout.addWidget(self.chat_scroll, 1)

        self.sources_widget = QWidget()
        sources_row = QHBoxLayout(self.sources_widget)
        sources_row.setContentsMargins(16, 0, 18, 8)
        self.sources_label = QLabel()
        self.sources_label.setObjectName("Sources")
        self.sources_label.setWordWrap(True)
        self.sources_label.setTextFormat(Qt.TextFormat.RichText)
        self.sources_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.sources_label.setOpenExternalLinks(True)
        sources_row.addWidget(self.sources_label)
        self.sources_widget.hide()
        layout.addWidget(self.sources_widget)
        return page

    def _build_tasks_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(18, 16, 14, 16)
        layout.setSpacing(20)

        self.workflow = WorkflowCard()
        self.workflow.load_demo()
        self.workflow.progress.connect(self._on_workflow_progress)
        self.workflow.toast.connect(self._toast)
        self.workflow.demo_state.connect(self._on_demo_state)
        self.workflow.rerun.connect(self._on_workflow_rerun)
        self.workflow.stop_requested.connect(self._on_workflow_stop_request)
        layout.addWidget(self.workflow)

        quick_wrap = QWidget()
        quick_box = QVBoxLayout(quick_wrap)
        quick_box.setContentsMargins(0, 0, 0, 0)
        quick_box.setSpacing(8)
        quick_title = QLabel("Quick actions")
        quick_title.setObjectName("SectionLabel")
        quick_title.setContentsMargins(2, 0, 2, 0)
        quick_box.addWidget(quick_title)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self._quick_cards: list[QuickActionCard] = []
        for index, (name, hint, icon_name, command, done) in enumerate(
            _QUICK_ACTIONS
        ):
            card = QuickActionCard(name, hint, icon_name)
            card.clicked.connect(
                lambda _checked=False, c=card, cmd=command, msg=done, n=name: self._run_quick_action(
                    c, cmd, msg, n
                )
            )
            grid.addWidget(card, index // 3, index % 3)
            self._quick_cards.append(card)
        quick_box.addLayout(grid)
        layout.addWidget(quick_wrap)
        layout.addStretch(1)
        scroll.setWidget(body)
        page_layout.addWidget(scroll)

        # Hidden compatibility layer for task sessions and history tests.
        self.task_side = QFrame(self)
        self.task_side.hide()
        self.task_menu = QPushButton("☰", self)
        self.task_menu.setObjectName("TaskMenu")
        self.task_menu.setFixedSize(34, 34)
        self.task_menu.hide()
        self.task_scroll = QScrollArea(self)
        self.task_scroll.hide()
        self.task_container = QWidget()
        self.task_log = QVBoxLayout(self.task_container)
        self.task_log.setContentsMargins(0, 2, 6, 2)
        self.task_log.setSpacing(8)
        self.task_log.addStretch(1)
        self.task_scroll.setWidget(self.task_container)
        self.task_history_layout = QVBoxLayout()
        self.task_history_layout.setSpacing(4)
        self.task_history_buttons: list[QPushButton] = []
        self.task_input = QLineEdit(self)
        self.task_input.hide()
        self.task_input.returnPressed.connect(self._submit_task)
        return page

    def _build_files_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.files_scroll = scroll
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(18, 16, 14, 16)
        layout.setSpacing(20)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        top = QWidget()
        top_box = QVBoxLayout(top)
        top_box.setContentsMargins(0, 0, 0, 0)
        top_box.setSpacing(8)
        device = QFrame()
        device.setObjectName("Device")
        dev_row = QHBoxLayout(device)
        dev_row.setContentsMargins(12, 12, 12, 12)
        dev_row.setSpacing(12)
        dev_badge = QLabel()
        dev_badge.setObjectName("DeviceIcon")
        dev_badge.setFixedSize(34, 34)
        dev_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dev_badge.setPixmap(make_icon("smartphone", _ACCENT, 16).pixmap(16, 16))
        dev_row.addWidget(dev_badge)
        dev_info = QVBoxLayout()
        dev_info.setSpacing(1)
        dev_name = QLabel("Pixel 8")
        dev_name.setObjectName("DeviceName")
        dev_sub = QLabel("Same Wi-Fi · 82% battery")
        dev_sub.setObjectName("DeviceSub")
        dev_info.addWidget(dev_name)
        dev_info.addWidget(dev_sub)
        dev_row.addLayout(dev_info, 1)
        live = QHBoxLayout()
        live.setSpacing(6)
        live_dot = QLabel()
        live_dot.setObjectName("LiveDot")
        live_dot.setFixedSize(6, 6)
        live_dot.setStyleSheet(f"background: {_ACCENT}; border-radius: 3px;")
        live.addWidget(live_dot)
        live_text = QLabel("Connected" if _telegram_configured() else "Not linked")
        live_text.setObjectName("Live")
        live.addWidget(live_text)
        dev_row.addLayout(live)
        top_box.addWidget(device)

        self.drop_zone = DropZone()
        self.drop_zone.browse.connect(self._pick_files)
        self.drop_zone.files_dropped.connect(self._send_files)
        top_box.addWidget(self.drop_zone)
        layout.addWidget(top)

        sent_wrap = QWidget()
        sent_box = QVBoxLayout(sent_wrap)
        sent_box.setContentsMargins(0, 0, 0, 0)
        sent_box.setSpacing(8)
        sent_label = QLabel("Sent")
        sent_label.setObjectName("SectionLabel")
        sent_label.setContentsMargins(2, 0, 2, 0)
        sent_box.addWidget(sent_label)
        sent_list = QFrame()
        sent_list.setObjectName("FileList")
        self.sent_list_layout = QVBoxLayout(sent_list)
        self.sent_list_layout.setContentsMargins(0, 0, 0, 0)
        self.sent_list_layout.setSpacing(0)
        self.sent_empty = QLabel("No files sent yet.")
        self.sent_empty.setObjectName("Muted")
        self.sent_empty.setContentsMargins(12, 10, 12, 10)
        self.sent_list_layout.addWidget(self.sent_empty)
        sent_box.addWidget(sent_list)
        layout.addWidget(sent_wrap)
        self._sent_rows: list[SentFileRow] = []

        incoming_wrap = QWidget()
        incoming_box = QVBoxLayout(incoming_wrap)
        incoming_box.setContentsMargins(0, 0, 0, 0)
        incoming_box.setSpacing(8)
        incoming_head = QHBoxLayout()
        incoming_head.setContentsMargins(2, 0, 2, 0)
        incoming_title = QLabel("From your phone")
        incoming_title.setObjectName("SectionLabel")
        incoming_head.addWidget(incoming_title)
        incoming_head.addStretch(1)
        open_folder = QPushButton("Open folder")
        open_folder.setObjectName("LinkButton")
        open_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        open_folder.clicked.connect(self._open_drop_folder)
        incoming_head.addWidget(open_folder)
        incoming_box.addLayout(incoming_head)
        incoming_list = QFrame()
        incoming_list.setObjectName("FileList")
        self.incoming_layout = QVBoxLayout(incoming_list)
        self.incoming_layout.setContentsMargins(0, 0, 0, 0)
        self.incoming_layout.setSpacing(0)
        incoming_box.addWidget(incoming_list)
        layout.addWidget(incoming_wrap)
        layout.addStretch(1)
        scroll.setWidget(body)

        # Hidden compatibility widgets for the earlier share tests/callers.
        self.file_send_button = QPushButton("Select & Send File to Phone", self)
        self.file_send_button.hide()
        self.file_send_button.clicked.connect(self._pick_files)
        self.autocopy = QCheckBox("Auto-Copy", self)
        self.autocopy.setChecked(True)
        self.autocopy.hide()
        self.phone_preview = QLabel(self)
        self.phone_preview.hide()
        self.copy_button = QPushButton("Copy", self)
        self.copy_button.hide()
        self.copy_button.clicked.connect(self._copy_phone_preview)
        self.push_button = QPushButton("Push PC Clipboard to Phone", self)
        self.push_button.hide()
        self.push_button.clicked.connect(self._push_clipboard)
        self.phone_input = QLineEdit(self)
        self.phone_input.hide()
        self.phone_input.returnPressed.connect(self._push_quick_text)
        self.file_status = QLabel(self)
        self.file_status.hide()
        self.sent_status = QLabel(self)
        self.sent_status.hide()
        self.phone_status = QLabel(self)
        self.phone_status.hide()
        self.received_rows = QVBoxLayout()
        self.received_empty = QLabel(self)
        self.received_empty.hide()
        self.backend_label = QLabel(self)
        self.backend_label.hide()

        self.phone_text.connect(self._show_phone_text)
        self.phone_file.connect(self._show_saved_file)
        self.phone_status_text.connect(self._set_phone_status)
        self.file_status_text.connect(self._set_file_status)
        self.refresh_received_files()
        return scroll

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self.input and event.type() in (
            QEvent.Type.FocusIn,
            QEvent.Type.FocusOut,
        ):
            self.composer_row.setProperty(
                "focused", event.type() == QEvent.Type.FocusIn
            )
            repolish(self.composer_row)
        return super().eventFilter(watched, event)

    # ------------------------------------------------------------------
    # Navigation, window behaviour, notifications
    # ------------------------------------------------------------------
    def _select(self, key: str) -> None:
        if key == "files":
            key = "share"
        if key not in _TABS:
            key = "chat"
        self.stack.setCurrentIndex(_TABS[key])
        for name, tab in self._tabs.items():
            tab.setChecked(name == key)
            tab.set_active(name == key)
        if key == "share":
            self.refresh_received_files()

    def show_expanded(self, tab: str = "chat") -> None:
        self._select(tab)
        self.show()
        self.raise_()
        self.activateWindow()
        if self.config.get("ui.always_on_top", True):
            _raise_to_front(self)
        if self.stack.currentIndex() == 0:
            self.input.setFocus()

    def show_window(self) -> None:
        self.show_expanded("share" if self.stack.currentIndex() == 2 else (
            "tasks" if self.stack.currentIndex() == 1 else "chat"
        ))

    def show_chat(self) -> None:
        self.show_expanded("chat")
        self._scroll_bottom()

    def hide_chat(self) -> None:
        if self._quitting:
            return
        self.hide()
        self._notify_hidden()

    def toggle_chat(self) -> None:
        if self.isVisible() and self.isActiveWindow():
            self.hide_chat()
        else:
            self.show_chat()

    def _toggle_pin(self, checked: bool) -> None:
        pos = self.pos()
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(checked))
        self.pin_button.setIcon(make_icon("pin", _ACCENT if checked else _MUTED, 16))
        if was_visible:
            self.show()
            self.move(pos)
            if checked:
                _raise_to_front(self)

    def _on_input_changed(self, text: str) -> None:
        self.send_button.setEnabled(bool((text or "").strip()))

    def _submit(self) -> None:
        if self._quitting:
            return
        text = (self.input.text() or "").strip()
        if not text:
            return
        self.input.clear()
        self.text_submitted.emit(text)

    def _submit_task(self) -> None:
        if self._quitting:
            return
        text = (self.task_input.text() or "").strip()
        if not text:
            return
        self.task_input.clear()
        self.task_submitted.emit(text)

    def _on_notify_toggled(self, checked: bool) -> None:
        self._apply_notify(checked)
        self.notify_toggled.emit(bool(checked))

    def _apply_notify(self, enabled: bool) -> None:
        self.workflow.set_notify_state(bool(enabled))
        self.hint_label.setText(
            "Phone alerts are on · one short text when a task finishes"
            if enabled
            else "Phone alerts are off"
        )
        self.hint_label.setToolTip(self._status_hint)

    def set_notify(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self.notify_button.blockSignals(True)
        self.notify_button.setChecked(enabled)
        self.notify_button.blockSignals(False)
        self.notify_button._sync(enabled)
        self._apply_notify(enabled)

    def set_status_hint(self, text: str) -> None:
        self._status_hint = (text or "").strip()
        self.hint_label.setToolTip(self._status_hint)

    def set_backend(self, text: str) -> None:
        self.backend_label.setText(text or "")
        self.status_label.setToolTip(text or "")

    def open_config(self) -> None:
        try:
            path = self.config.path
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                self.config.save()
            os.startfile(str(path))
        except Exception as exc:  # noqa: BLE001
            log.debug("Could not open config: %s", exc)

    # ------------------------------------------------------------------
    # State, pulse, quick actions, workflow
    # ------------------------------------------------------------------
    def set_state(self, state: str) -> None:
        self._state = state
        if self._status_from_demo and state == "idle":
            return
        self.status_label.setText(_STATUS.get(state, state.replace("_", " ").title()))
        if state in ("thinking", "answering"):
            self._start_pulse()
            if self._stream_bubble is None:
                self._show_typing()
        else:
            self._stop_pulse()
            self.hide_typing()

    def _start_pulse(self) -> None:
        if not self._pulse_timer.isActive():
            self._pulse_timer.start()

    def _stop_pulse(self) -> None:
        self._pulse_timer.stop()
        self._pulse_dim = False
        self.pulse.setStyleSheet(f"background: {_ACCENT}; border-radius: 3px;")

    def _tick_pulse(self) -> None:
        self._pulse_dim = not self._pulse_dim
        color = "#B9C4F2" if self._pulse_dim else _ACCENT
        self.pulse.setStyleSheet(f"background: {color}; border-radius: 3px;")

    def _on_demo_state(self, running: bool) -> None:
        self._status_from_demo = bool(running)
        if running:
            self.status_label.setText("Working on it…")
            self._start_pulse()
        else:
            self.status_label.setText(_STATUS.get(self._state, "All done"))
            if self._state not in ("thinking", "answering"):
                self._stop_pulse()

    def _on_workflow_progress(self, done: int, total: int, running: bool) -> None:
        self._tabs["tasks"].set_count(f"{done}/{total}", running and total > 0)
        if self._status_from_demo and not running:
            self._status_from_demo = False
            self.status_label.setText(_STATUS.get(self._state, "All done"))

    def _run_quick_action(
        self, card: QuickActionCard, command: str, done_msg: str, name: str
    ) -> None:
        if card.is_busy():
            return
        if not command:
            self._toast("Tell me which app to uninstall")
            self.show_chat()
            self.input.setText("uninstall ")
            self.input.setFocus()
            return
        card.set_state("busy")
        self._last_task_command = command
        self._next_workflow_title = _pretty_task_title(command)
        self.task_submitted.emit(command)
        QTimer.singleShot(900, lambda: self._finish_quick(card, done_msg))

    def _finish_quick(self, card: QuickActionCard, done_msg: str) -> None:
        card.set_state("ok")
        self._toast(done_msg)
        QTimer.singleShot(1300, lambda: card.set_state("idle"))

    def _toast(self, message: str) -> None:
        self.toast.show_message(message)

    def _on_workflow_rerun(self) -> None:
        if self._last_task_command:
            self.task_submitted.emit(self._last_task_command)
        else:
            self._toast("Nothing to run yet")

    def _on_workflow_stop_request(self) -> None:
        self._toast("Stopped")

    def begin_steps(self, steps: list[str], view: str = "chat") -> None:
        labels = [str(step) for step in (steps or [])]
        if not labels:
            labels = ["Working on it"]
        self._workflow_active = True
        if view == "tasks":
            title = self._next_workflow_title or _pretty_task_title(
                self._last_task_command or labels[0]
            )
        else:
            title = _pretty_task_title(labels[0])
        self._next_workflow_title = ""
        self.workflow.start_real(title, labels)

    def update_step(self, index: int, state: str) -> None:
        mapped = "active" if state in ("running", "active") else state
        self.workflow.update_real_step(index, mapped)

    def end_steps(self) -> None:
        if self._workflow_active or self.workflow.has_real_steps():
            self._workflow_active = False
            self.workflow.finish_real()

    # ------------------------------------------------------------------
    # Inline approval card
    # ------------------------------------------------------------------
    @property
    def confirm_active(self) -> bool:
        return self._confirm_active

    def show_confirm(self, hint: str, command: str = "") -> None:
        self.hide_confirm()
        self._confirm_active = True
        sub = "Needs your approval · Allow once to continue"
        card = ApprovalCard(hint or "Are you sure?", sub, command)
        card.decided.connect(self._resolve_confirm)
        self._approval = card
        self._insert_chat(card)
        self._confirm_hint = hint or "Are you sure?"
        self._scroll_bottom()

    def _resolve_confirm(self, accepted: bool) -> None:
        if self._quitting:
            return
        self.hide_confirm()
        self.confirm_response.emit(bool(accepted))

    def hide_confirm(self) -> None:
        self._confirm_active = False
        card = self._approval
        self._approval = None
        if card is not None:
            self.chat_layout.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        self.confirm_frame.hide()

    # ------------------------------------------------------------------
    # Chat thread
    # ------------------------------------------------------------------
    def _content_width_for(self, role: str) -> int:
        viewport = max(260, self.chat_scroll.viewport().width() - 32)
        total = max(220, int(viewport * 0.86))
        # User bubbles include horizontal padding (border-box) and wrap a little earlier.
        return max(220, total - 64) if role == "user" else total

    def _insert_chat(self, widget: QWidget) -> None:
        alignment = Qt.AlignmentFlag(0)
        if isinstance(widget, Bubble):
            alignment = (
                Qt.AlignmentFlag.AlignRight
                if widget.role == "user"
                else Qt.AlignmentFlag.AlignLeft
            )
        else:
            alignment = Qt.AlignmentFlag.AlignLeft
        self.chat_layout.insertWidget(
            max(1, self.chat_layout.count() - 1), widget, 0, alignment
        )
        widget.show()

    def _sync_bubble_widths(self) -> None:
        for index in range(self.chat_layout.count()):
            widget = self.chat_layout.itemAt(index).widget()
            if isinstance(widget, Bubble):
                widget.set_max_content_width(self._content_width_for(widget.role))

    def add_user_message(self, text: str) -> None:
        self.hide_typing()
        bubble = Bubble("user", text)
        bubble.set_max_content_width(self._content_width_for("user"))
        self._insert_chat(bubble)
        self._scroll_bottom()

    def add_assistant_message(self, text: str) -> None:
        self.hide_typing()
        bubble = Bubble("assistant", text)
        bubble.set_max_content_width(self._content_width_for("assistant"))
        self._insert_chat(bubble)
        self._scroll_bottom()

    def begin_assistant(self) -> Bubble:
        self.hide_typing()
        bubble = Bubble("assistant", "")
        bubble.set_max_content_width(self._content_width_for("assistant"))
        bubble.set_streaming(True)
        self._insert_chat(bubble)
        self._stream_bubble = bubble
        self._scroll_bottom()
        return bubble

    def append_answer(self, delta: str) -> None:
        bubble = self._stream_bubble or self.begin_assistant()
        bubble.append(delta or "")
        self._scroll_bottom()

    def finish_answer(self, text: str) -> None:
        self.hide_typing()
        bubble = self._stream_bubble
        self._stream_bubble = None
        final = (text or "").strip()
        if bubble is not None:
            bubble.set_streaming(False)
            if final:
                bubble.set_markdown(final)
            elif not bubble.text().strip():
                self.chat_layout.removeWidget(bubble)
                bubble.deleteLater()
        elif final:
            self.add_assistant_message(final)
        self._scroll_bottom()

    def load_history(self, rows: list[dict]) -> None:
        self.clear_chat()
        for row in rows or []:
            role = row.get("role", "assistant")
            text = row.get("text", "")
            if role not in ("user", "assistant") or not text:
                continue
            bubble = Bubble(role, text)
            bubble.set_max_content_width(self._content_width_for(role))
            self._insert_chat(bubble)
        self._auto_scroll = True
        self._scroll_bottom()
        QTimer.singleShot(0, self._scroll_bottom)

    def clear_chat(self) -> None:
        self.hide_typing()
        self.hide_confirm()
        self._stream_bubble = None
        for index in range(self.chat_layout.count() - 1, -1, -1):
            widget = self.chat_layout.itemAt(index).widget()
            if widget is not None and widget is not self._day_label:
                self.chat_layout.takeAt(index)
                widget.setParent(None)
                widget.deleteLater()
        self._auto_scroll = True

    def set_sources(self, sources) -> None:
        rows = []
        for source in sources or []:
            if isinstance(source, dict):
                url = source.get("url") or source.get("href") or ""
                title = source.get("title") or source.get("name") or url
            else:
                url = str(source)
                title = url
            if not url:
                continue
            rows.append(
                f'<a href="{html.escape(url, quote=True)}" '
                f'style="color:{_ACCENT};text-decoration:none">'
                f"{html.escape(str(title))}</a>"
            )
        if not rows:
            self._sources_html = ""
            self.sources_label.clear()
            self.sources_widget.hide()
            return
        self._sources_html = " · ".join(rows)
        self.sources_label.setText(
            f"<span style='color:{_MUTED}'>Sources</span>&nbsp;&nbsp;{self._sources_html}"
        )
        self.sources_widget.show()

    def _show_typing(self) -> None:
        if self._typing is not None:
            return
        self._typing = TypingIndicator()
        self._insert_chat(self._typing)
        self._scroll_bottom()

    def hide_typing(self) -> None:
        typing = self._typing
        self._typing = None
        if typing is not None:
            typing.stop()
            self.chat_layout.removeWidget(typing)
            typing.setParent(None)
            typing.deleteLater()

    def _scroll_bottom(self) -> None:
        bar = self.chat_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _on_scroll_range_changed(self, _minimum: int, _maximum: int) -> None:
        if self._auto_scroll:
            QTimer.singleShot(0, self._scroll_bottom)

    def _on_scroll_value_changed(self, value: int) -> None:
        bar = self.chat_scroll.verticalScrollBar()
        self._auto_scroll = value >= max(0, bar.maximum() - 4)

    # ------------------------------------------------------------------
    # Task session compatibility (hidden side/log)
    # ------------------------------------------------------------------
    def _clear_task_log(self) -> None:
        for index in range(self.task_log.count() - 1, -1, -1):
            widget = self.task_log.itemAt(index).widget()
            if widget is not None:
                self.task_log.takeAt(index)
                widget.setParent(None)
                widget.deleteLater()

    def add_task_message(self, role: str, text: str) -> None:
        self.task_messages.append({"role": role, "text": text})
        label = QLabel(text)
        label.setWordWrap(True)
        self.task_log.insertWidget(max(0, self.task_log.count() - 1), label)
        label.hide()

    def open_task_session(self, session: dict) -> None:
        if not isinstance(session, dict):
            return
        self._clear_task_log()
        self.task_session_id = session.get("id")
        self.task_messages = [
            {"role": str(m.get("role", "assistant")), "text": str(m.get("text", ""))}
            for m in (session.get("messages") or [])
            if isinstance(m, dict)
        ]
        for message in self.task_messages:
            label = QLabel(message["text"])
            label.setWordWrap(True)
            self.task_log.insertWidget(max(0, self.task_log.count() - 1), label)
            label.hide()
        title = session.get("title") or ""
        if title:
            self._next_workflow_title = _pretty_task_title(title)

    def _new_task(self) -> None:
        self._clear_task_log()
        self.task_messages = []
        self.task_session_id = None
        self._next_workflow_title = ""
        self._last_task_command = ""
        self.task_new_requested.emit()

    def set_task_sessions(self, sessions: list[dict]) -> None:
        for button in self.task_history_buttons:
            button.setParent(None)
            button.deleteLater()
        self.task_history_buttons = []
        self._task_session_list = list(sessions or [])
        for session in self._task_session_list:
            title = str(session.get("title") or "Task")
            button = QPushButton(title)
            button.setObjectName("TaskHistory")
            button.clicked.connect(
                lambda _checked=False, s=session: self.open_task_session(s)
            )
            self.task_history_layout.addWidget(button)
            self.task_history_buttons.append(button)

    # ------------------------------------------------------------------
    # Files tab: send, receive, open
    # ------------------------------------------------------------------
    @staticmethod
    def _format_size(size: int) -> str:
        size = max(0, int(size or 0))
        if size < 1024:
            return f"{size} B"
        if size < 1024 * 1024:
            return f"{max(1, round(size / 1024))} KB"
        return f"{size / (1024 * 1024):.1f} MB"

    def _pick_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Send to phone")
        if paths:
            self._send_files(paths)

    def _send_files(self, paths: list[str]) -> None:
        for path in paths or []:
            try:
                source = str(path)
                if not os.path.isfile(source):
                    continue
                name = os.path.basename(source)
                size_text = self._format_size(os.path.getsize(source))
            except OSError:
                continue
            row = SentFileRow(name, size_text, _type_icon(name))
            row.set_progress(8)
            self.sent_list_layout.insertWidget(0, row)
            self.sent_empty.hide()
            self._sent_rows.append(row)
            self._send_rows_by_path[source] = row
            timer = QTimer(self)
            timer.setInterval(70)
            progress = [8]

            def tick(p=progress, r=row, t=timer):
                if not t.isActive():
                    return
                p[0] = min(92, p[0] + 11)
                r.set_progress(p[0])
                if p[0] >= 92:
                    t.stop()

            timer.timeout.connect(tick)
            timer.start()
            self._sent_timers[source] = timer
            self._set_file_status(f"Sending {name}…")

            def worker(src=source):
                try:
                    from tools import telegram_bridge

                    ok, message = telegram_bridge.send_document(src)
                except Exception as exc:  # noqa: BLE001
                    ok, message = False, str(exc)
                self.send_done.emit(src, bool(ok), message or "")

            threading.Thread(target=worker, daemon=True).start()

    def _on_send_done(self, path: str, ok: bool, message: str) -> None:
        timer = self._sent_timers.pop(path, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        row = self._send_rows_by_path.pop(path, None)
        if row is None:
            return
        if ok:
            row.set_progress(100)
            row.set_delivered()
            self._toast(message or f"Sent {os.path.basename(path)} to your phone")
        else:
            row.set_error("Failed")
            self._toast(message or "Couldn't send that file")
        self._set_file_status(message)

    def refresh_received_files(self) -> None:
        if not hasattr(self, "incoming_layout"):
            return
        for index in range(self.incoming_layout.count() - 1, -1, -1):
            widget = self.incoming_layout.itemAt(index).widget()
            if widget is not None:
                self.incoming_layout.takeAt(index)
                widget.setParent(None)
                widget.deleteLater()
        try:
            from tools import telegram_bridge

            rows = telegram_bridge.recent_files(20)
        except Exception:
            rows = []
        if not rows:
            empty = QLabel("Nothing received yet.")
            empty.setObjectName("Muted")
            empty.setContentsMargins(12, 10, 12, 10)
            self.incoming_layout.addWidget(empty)
        else:
            for pos, item in enumerate(rows):
                path = str(item.get("path") or "")
                name = str(item.get("name") or os.path.basename(path))
                sub = (
                    f"{self._format_size(item.get('size', 0))} · "
                    f"{_relative_time(float(item.get('mtime') or 0))}"
                )
                if pos:
                    sep = QFrame()
                    sep.setObjectName("FileSep")
                    sep.setFixedHeight(1)
                    self.incoming_layout.addWidget(sep)
                row = IncomingFileRow(
                    name,
                    sub,
                    _type_icon(name),
                    lambda _=False, p=path: self._open_file(p),
                    lambda _=False, p=path: self._reveal_file(p),
                )
                self.incoming_layout.addWidget(row)
        self._files_dot.setVisible(bool(rows))

    def _open_file(self, path: str) -> None:
        try:
            if not os.path.exists(path):
                self._toast("That file is no longer there")
                return
            os.startfile(path)
        except Exception as exc:  # noqa: BLE001
            log.debug("Could not open file: %s", exc)
            self._toast("Couldn't open that file")

    def _reveal_file(self, path: str) -> None:
        try:
            subprocess.Popen(["explorer", f"/select,{os.path.normpath(path)}"])
        except Exception as exc:  # noqa: BLE001
            log.debug("Could not reveal file: %s", exc)

    def _open_drop_folder(self) -> None:
        try:
            from tools import telegram_bridge

            folder = telegram_bridge.DROP_DIR
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(str(folder))
        except Exception as exc:  # noqa: BLE001
            log.debug("Could not open drop folder: %s", exc)
            self._toast("Couldn't open the TelegramDrop folder")

    def _show_phone_text(self, text: str) -> None:
        if self._quitting or not (text or "").strip():
            return
        message = text.strip()
        self._last_phone_text = message
        self.add_user_message(message)
        self.text_submitted.emit(message)

    def _show_saved_file(self, path: str) -> None:
        name = os.path.basename(path or "")
        self.refresh_received_files()
        if name:
            self.add_assistant_message(f"Saved `{name}` from your phone.")
            self._toast(f"Saved {name}")

    def _set_phone_status(self, message: str) -> None:
        self.phone_status.setText(message or "")
        if message:
            self._toast(message)

    def _set_file_status(self, message: str) -> None:
        self.file_status.setText(message or "")
        self.sent_status.setText(message or "")

    def _copy_phone_preview(self) -> None:
        if getattr(self, "_last_phone_text", ""):
            QApplication.clipboard().setText(self._last_phone_text)
            self._toast("Copied to clipboard")

    def _push_clipboard(self) -> None:
        text = QApplication.clipboard().text().strip()
        if not text:
            self._toast("Clipboard is empty")
            return

        def worker():
            try:
                from tools import telegram_bridge

                ok = telegram_bridge.send_message(text)
                self.phone_status_text.emit(
                    "Clipboard sent to your phone" if ok else "Couldn't send to your phone"
                )
            except Exception as exc:  # noqa: BLE001
                self.phone_status_text.emit(str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _push_quick_text(self) -> None:
        text = (self.phone_input.text() or "").strip()
        if not text:
            return
        self.phone_input.clear()

        def worker(message=text):
            try:
                from tools import telegram_bridge

                ok = telegram_bridge.send_message(message)
                self.phone_status_text.emit(
                    "Text sent to your phone" if ok else "Couldn't send to your phone"
                )
            except Exception as exc:  # noqa: BLE001
                self.phone_status_text.emit(str(exc))

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Tray, placement, shutdown
    # ------------------------------------------------------------------
    @staticmethod
    def _make_icon() -> QIcon:
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(_ACCENT))
        painter.drawRoundedRect(QRect(4, 4, 56, 56), 14, 14)
        painter.setPen(QColor("#FFFFFF"))
        font = QFont("Segoe UI", 30)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRect(4, 4, 56, 56), Qt.AlignmentFlag.AlignCenter, "J")
        painter.end()
        return QIcon(pixmap)

    def _build_tray(self) -> None:
        self.tray: QSystemTrayIcon | None = None
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            tray = QSystemTrayIcon(self._make_icon(), self)
            tray.setToolTip("Jimmy")
            menu = QMenu(self)
            menu.setObjectName("TrayMenu")
            show_action = QAction("Show Jimmy", menu)
            show_action.triggered.connect(self.show_chat)
            menu.addAction(show_action)
            config_action = QAction("Settings", menu)
            config_action.triggered.connect(self.open_config)
            menu.addAction(config_action)
            menu.addSeparator()
            quit_action = QAction("Quit Jimmy", menu)
            quit_action.triggered.connect(self.quit_requested.emit)
            menu.addAction(quit_action)
            tray.setContextMenu(menu)
            tray.activated.connect(self._on_tray_activated)
            tray.show()
            self.tray = tray
        except Exception as exc:  # noqa: BLE001
            log.debug("Tray unavailable: %s", exc)
            self.tray = None

    def _on_tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show_chat()

    def _notify_hidden(self) -> None:
        if self._tray_notice_shown or self.tray is None:
            return
        try:
            self._tray_notice_shown = True
            self.tray.showMessage(
                "Jimmy is still running",
                "Press Ctrl+J or click the tray icon to open him again.",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )
        except Exception:
            pass

    def _place(self, size: QSize) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            self.move(120, 80)
            return
        area = screen.availableGeometry()
        x = area.x() + (area.width() - size.width()) // 2
        y = area.y() + (area.height() - size.height()) // 2 - 10
        self.move(max(area.x(), x), max(area.y(), y))

    def prepare_quit(self) -> None:
        self._quitting = True
        for timer in self.findChildren(QTimer):
            timer.stop()
        for timer in list(self._sent_timers.values()):
            timer.stop()
        self._sent_timers.clear()
        self._stop_pulse()
        if self._typing is not None:
            self._typing.stop()
        self.toast.hide()
        if self.tray is not None:
            self.tray.hide()
        self.hide()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._quitting:
            event.accept()
            return
        event.ignore()
        self.hide_chat()
