"""The main frameless chat window (opens only with the hotkey)."""
from __future__ import annotations

import ctypes
import html
import logging
import os
import threading
from urllib.parse import urlparse

from PySide6.QtCore import (
    QPoint,
    QPointF,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QIcon,
    QPainter,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .. import paths
from ..config import Config
from .bubble import Bubble

log = logging.getLogger(__name__)

PILL = QSize(440, 115)
EXPANDED = QSize(500, 600)
_TABS = {"chat": 0, "tasks": 1, "clipboard": 2}

_STATUS = {
    "idle": "Ready when you are",
    "thinking": "Working on it…",
    "answering": "Answering…",
    "error": "Something went wrong",
}


def _raise_to_front(widget: QWidget) -> None:
    """Bring the palette to the foreground from a global hotkey.

    Windows normally forbids a background process from stealing focus.  A
    hotkey press is an explicit user request, so attach to the foreground
    thread just long enough to call ``SetForegroundWindow``.
    """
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


class JimmyWindow(QWidget):
    text_submitted = Signal(str)
    confirm_response = Signal(bool)
    quit_requested = Signal()
    config_requested = Signal()
    quick_action = Signal(str)
    phone_text = Signal(str)
    phone_file = Signal(str)
    phone_status_text = Signal(str)

    def __init__(self, config: Config) -> None:
        super().__init__()
        self.config = config
        self._state = "idle"
        self._view = "expanded"
        self._confirm_active = False
        self._sources_html = ""
        self._stream_bubble: Bubble | None = None
        self._quitting = False
        self._tray_notice_shown = False
        self._auto_scroll = True
        self._width_sync_pending = False
        self._tabs: dict[str, QPushButton] = {}

        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
        if config.get("ui.always_on_top", True):
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("Jimmy")
        self.setStyleSheet("")

        self._build_ui()
        self._build_tray()

        self.setFixedSize(EXPANDED)
        self._place(EXPANDED)
        self.set_state("idle")

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(0)

        self.panel = QFrame()
        self.panel.setObjectName("Panel")
        self.panel.setProperty("view", "expanded")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(38)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 175))
        self.panel.setGraphicsEffect(shadow)
        outer.addWidget(self.panel)

        self.panel_layout = QVBoxLayout(self.panel)
        self.panel_layout.setContentsMargins(18, 14, 18, 12)
        self.panel_layout.setSpacing(10)

        # State 1 — launcher pill --------------------------------------
        self.pill_widget = QWidget()
        self._build_pill()
        self.pill_widget.hide()
        self.panel_layout.addWidget(self.pill_widget)

        # State 2 — expanded card --------------------------------------
        self.expanded_widget = QWidget()
        expanded = QVBoxLayout(self.expanded_widget)
        expanded.setContentsMargins(0, 0, 0, 0)
        expanded.setSpacing(9)
        self.panel_layout.addWidget(self.expanded_widget)

        top = QHBoxLayout()
        top.setSpacing(6)
        tab_row = QHBoxLayout()
        tab_row.setSpacing(4)
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        for name in ("Chat", "Tasks", "Clipboard"):
            tab = QPushButton(name)
            tab.setObjectName("Tab")
            tab.setCheckable(True)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            key = name.lower()
            tab.clicked.connect(lambda _checked=False, k=key: self._select(k))
            self._tab_group.addButton(tab)
            self._tabs[key] = tab
            tab_row.addWidget(tab)
        top.addLayout(tab_row, 1)

        self.minimize_button = QPushButton("−")
        self.minimize_button.setObjectName("Close")
        self.minimize_button.setToolTip("Minimize to pill")
        self.minimize_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.minimize_button.clicked.connect(self.show_pill)
        top.addWidget(self.minimize_button)

        self.hide_button = QPushButton("✕")
        self.hide_button.setObjectName("Close")
        self.hide_button.setToolTip("Close Jimmy (Ctrl + J brings it back)")
        self.hide_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide_button.clicked.connect(self.hide_chat)
        top.addWidget(self.hide_button)
        expanded.addLayout(top)

        self.stack = QStackedWidget()
        expanded.addWidget(self.stack, 1)
        self.stack.addWidget(self._build_chat_page())
        self.stack.addWidget(self._build_tasks_page())
        self.stack.addWidget(self._build_clipboard_page())
        self._select("chat")

    def _build_pill(self) -> None:
        pill = QVBoxLayout(self.pill_widget)
        pill.setContentsMargins(0, 0, 0, 0)
        pill.setSpacing(7)

        header = QHBoxLayout()
        header.setContentsMargins(2, 0, 0, 0)
        title = QLabel((self.config.get("assistant.name", "Jimmy") or "Jimmy").strip() or "Jimmy")
        title.setObjectName("Name")
        header.addWidget(title, 1)
        close = QPushButton("✕")
        close.setObjectName("Close")
        close.setToolTip("Close Jimmy (Ctrl + J brings it back)")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.hide_chat)
        header.addWidget(close)
        pill.addLayout(header)

        row = QHBoxLayout()
        row.setSpacing(8)
        for label, key in (("Chat", "chat"), ("Tasks", "tasks"), ("Clipboard", "clipboard")):
            button = QPushButton(label)
            button.setObjectName("PillButton")
            button.setFixedHeight(38)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, k=key: self.show_expanded(k))
            row.addWidget(button, 1)
        pill.addLayout(row)

    def _build_chat_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)

        self.status_label = QLabel("Ready")
        self.status_label.setObjectName("Status")
        layout.addWidget(self.status_label)

        # Chat area -----------------------------------------------------
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.chat_container = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_container)
        self.chat_layout.setContentsMargins(1, 2, 6, 2)
        self.chat_layout.setSpacing(9)
        # Without this the scroll area squashes bubbles instead of scrolling,
        # which clips wrapped text inside the newest messages.
        self.chat_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinAndMaxSize)
        self.chat_layout.addStretch(1)
        self.chat_scroll.setWidget(self.chat_container)
        bar = self.chat_scroll.verticalScrollBar()
        bar.rangeChanged.connect(self._on_scroll_range_changed)
        bar.valueChanged.connect(self._on_scroll_value_changed)
        layout.addWidget(self.chat_scroll, 1)

        self.sources_label = QLabel()
        self.sources_label.setObjectName("Sources")
        self.sources_label.setWordWrap(True)
        self.sources_label.setTextFormat(Qt.TextFormat.RichText)
        self.sources_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.sources_label.setOpenExternalLinks(True)
        self.sources_label.hide()
        layout.addWidget(self.sources_label)

        # Confirmation card --------------------------------------------
        self.confirm_frame = QFrame()
        self.confirm_frame.setObjectName("Confirm")
        confirm_layout = QVBoxLayout(self.confirm_frame)
        confirm_layout.setContentsMargins(14, 11, 14, 11)
        confirm_layout.setSpacing(8)
        self.confirm_label = QLabel()
        self.confirm_label.setObjectName("ConfirmText")
        self.confirm_label.setWordWrap(True)
        confirm_layout.addWidget(self.confirm_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        self.confirm_no = QPushButton("Cancel")
        self.confirm_no.setObjectName("Ghost")
        self.confirm_no.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_no.clicked.connect(lambda: self.confirm_response.emit(False))
        buttons.addWidget(self.confirm_no)
        self.confirm_yes = QPushButton("Yes, do it")
        self.confirm_yes.setObjectName("Primary")
        self.confirm_yes.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_yes.clicked.connect(lambda: self.confirm_response.emit(True))
        buttons.addWidget(self.confirm_yes)
        confirm_layout.addLayout(buttons)
        self.confirm_frame.hide()
        layout.addWidget(self.confirm_frame)

        # Composer ------------------------------------------------------
        self.input_bar = QWidget()
        input_layout = QHBoxLayout(self.input_bar)
        input_layout.setContentsMargins(0, 0, 0, 0)
        input_layout.setSpacing(8)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask anything, or type a command…")
        self.input.setClearButtonEnabled(True)
        self.input.returnPressed.connect(self._submit)
        input_layout.addWidget(self.input, 1)
        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("Primary")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.clicked.connect(self._submit)
        input_layout.addWidget(self.send_button)
        layout.addWidget(self.input_bar)

        # Footer --------------------------------------------------------
        self.footer_widget = QWidget()
        footer = QHBoxLayout(self.footer_widget)
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        self.backend_label = QLabel("Ollama · huihui_ai/llama3.2-abliterate:3b")
        self.backend_label.setObjectName("Backend")
        footer.addWidget(self.backend_label, 1)
        hotkey_display = (
            (self.config.get("assistant.hotkey", "ctrl+j") or "ctrl+j")
            .upper()
            .replace("+", " + ")
        )
        self.hint_label = QLabel(f"{hotkey_display} to chat")
        self.hint_label.setObjectName("Backend")
        footer.addWidget(self.hint_label)
        layout.addWidget(self.footer_widget)
        return page

    def _build_tasks_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(1, 2, 6, 2)
        layout.setSpacing(8)
        for title, hint, command in (
            ("Scan PC Temp", "Find temp and cache junk", "scan my pc for junk"),
            ("Delete Scanned Junk", "Remove what the last scan found", "delete them"),
            ("GTA V Game Mode", "High performance + Windows Game Mode", "enable game mode"),
            ("Open Chrome Incognito", "Private browsing window", "open incognito"),
            ("PC Specs", "CPU, GPU, RAM and storage", "pc specs"),
        ):
            card = QPushButton(title)
            card.setObjectName("TaskCard")
            card.setToolTip(hint)
            card.setMinimumHeight(48)
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.clicked.connect(lambda _checked=False, c=command: self.quick_action.emit(c))
            layout.addWidget(card)
        layout.addStretch(1)
        scroll.setWidget(body)
        return scroll

    def _build_clipboard_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(1, 2, 6, 2)
        layout.setSpacing(7)

        layout.addWidget(self._section("From Phone"))
        phone_card = self._card()
        phone_box = QVBoxLayout(phone_card)
        phone_box.setContentsMargins(12, 10, 12, 10)
        phone_box.setSpacing(8)
        self.phone_preview = QLabel("Waiting for phone sync…")
        self.phone_preview.setObjectName("Muted")
        self.phone_preview.setWordWrap(True)
        self.phone_preview.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self.phone_preview.setMinimumHeight(42)
        phone_box.addWidget(self.phone_preview)
        phone_row = QHBoxLayout()
        phone_row.setSpacing(8)
        self.copy_button = QPushButton("Copy")
        self.copy_button.setObjectName("Ghost")
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.clicked.connect(self._copy_phone_preview)
        phone_row.addWidget(self.copy_button)
        phone_row.addStretch(1)
        self.autocopy = QCheckBox("Auto-Copy")
        self.autocopy.setToolTip("Copy incoming phone text to the clipboard (Ctrl+V)")
        self.autocopy.setObjectName("Switch")
        self.autocopy.setChecked(True)
        self.autocopy.setCursor(Qt.CursorShape.PointingHandCursor)
        phone_row.addWidget(self.autocopy)
        phone_box.addLayout(phone_row)
        layout.addWidget(phone_card)

        layout.addWidget(self._section("Recent Clips (Last 5)"))
        self.clip_labels: list[QLabel] = []
        for text in self._recent_clips():
            row = QFrame()
            row.setObjectName("ClipRow")
            row.setMinimumHeight(30)
            line = QHBoxLayout(row)
            line.setContentsMargins(10, 5, 10, 5)
            label = QLabel(text)
            label.setObjectName("Muted")
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            line.addWidget(label, 1)
            layout.addWidget(row)
            self.clip_labels.append(label)

        layout.addWidget(self._section("Send to Phone"))
        send_card = self._card()
        send_box = QVBoxLayout(send_card)
        send_box.setContentsMargins(12, 10, 12, 10)
        send_box.setSpacing(8)
        self.phone_input = QLineEdit()
        self.phone_input.setPlaceholderText("Quick text to send…")
        self.phone_input.returnPressed.connect(self._push_quick_text)
        send_box.addWidget(self.phone_input)
        self.push_button = QPushButton("Push PC Clipboard to Phone")
        self.push_button.setObjectName("Primary")
        self.push_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.push_button.clicked.connect(self._push_clipboard)
        send_box.addWidget(self.push_button)
        drop_button = QPushButton("Open Drop Folder")
        drop_button.setObjectName("Ghost")
        drop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        drop_button.clicked.connect(self._open_drop_folder)
        send_box.addWidget(drop_button)
        self.phone_status = QLabel(
            "Connected to Telegram"
            if _telegram_configured()
            else "Add TELEGRAM_BOT_TOKEN & TELEGRAM_USER_ID in .env"
        )
        self.phone_status.setObjectName("Muted")
        send_box.addWidget(self.phone_status)
        layout.addWidget(send_card)

        self.phone_text.connect(self._show_phone_text)
        self.phone_file.connect(self._show_saved_file)
        self.phone_status_text.connect(self._set_phone_status)

        layout.addStretch(1)
        scroll.setWidget(body)
        return scroll

    @staticmethod
    def _card() -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        return card

    @staticmethod
    def _section(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("CardTitle")
        return label

    @staticmethod
    def _recent_clips() -> list[str]:
        try:
            from ..core import system

            current = " ".join((system.clipboard_get() or "").split())
        except Exception:
            current = ""
        return [current[:80] if current else "No clips yet"] + ["—"] * 4

    # -- clipboard tab (Telegram bridge) --------------------------------
    def _show_phone_text(self, text: str) -> None:
        """Run on the UI thread via the phone_text signal."""
        self.phone_preview.setText(text)
        self._prepend_clip(text)
        if self.autocopy.isChecked():
            try:
                import pyperclip

                pyperclip.copy(text)
            except Exception as exc:
                log.debug("auto-copy from phone failed: %s", exc)

    def _prepend_clip(self, text: str) -> None:
        text = " ".join(text.split())[:80] or "No clips yet"
        for index in range(len(self.clip_labels) - 1, 0, -1):
            self.clip_labels[index].setText(self.clip_labels[index - 1].text())
        self.clip_labels[0].setText(text)

    def _show_saved_file(self, name: str) -> None:
        self.phone_status.setText(f"Saved: {name}")

    def _set_phone_status(self, text: str) -> None:
        self.phone_status.setText(text)
        if text == "Sent to phone":
            self._flash_button(self.push_button, "Sent!")

    @staticmethod
    def _flash_button(button: QPushButton, text: str) -> None:
        original = button.text()
        button.setText(text)
        QTimer.singleShot(1400, lambda: button.setText(original))

    def _copy_phone_preview(self) -> None:
        try:
            from ..core import system

            system.clipboard_set(self.phone_preview.text())
            self._flash_button(self.copy_button, "Copied!")
        except Exception as exc:
            log.debug("phone preview copy failed: %s", exc)

    def _push_clipboard(self) -> None:
        try:
            from ..core import system

            text = system.clipboard_get()
        except Exception:
            text = ""
        self.on_send_to_phone(text or self.phone_preview.text())

    def _push_quick_text(self) -> None:
        text = self.phone_input.text().strip()
        if not text:
            return
        self.phone_input.clear()
        self.on_send_to_phone(text)

    def on_send_to_phone(self, text: str) -> None:
        """Send through Telegram without blocking the UI thread."""
        if not text.strip():
            self.phone_status.setText("Nothing to send.")
            return
        if not _telegram_configured():
            self.phone_status.setText(
                "Add TELEGRAM_BOT_TOKEN & TELEGRAM_USER_ID in .env"
            )
            return
        self.phone_status.setText("Sending…")
        threading.Thread(
            target=self._send_to_phone, args=(text,), daemon=True, name="telegram-send"
        ).start()

    def _send_to_phone(self, text: str) -> None:
        from tools import telegram_bridge

        ok = telegram_bridge.send_message(text)
        self.phone_status_text.emit(
            "Sent to phone" if ok else "Couldn't reach Telegram. Check the token."
        )

    def _open_drop_folder(self) -> None:
        folder = r"C:\Users\Nishant\Downloads\TelegramDrop"
        try:
            os.makedirs(folder, exist_ok=True)
            from ..core import system

            system.open_path(folder)
        except Exception as exc:
            log.debug("could not open drop folder: %s", exc)

    # ------------------------------------------------------------------
    def _build_tray(self) -> None:
        self.tray: QSystemTrayIcon | None = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = self._make_icon()
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Jimmy — your desktop assistant")
        menu = QMenu()
        hint_action = QAction("Open chat: Ctrl + J", menu)
        hint_action.setEnabled(False)
        menu.addAction(hint_action)
        menu.addSeparator()
        settings_action = QAction("Open settings", menu)
        settings_action.triggered.connect(lambda *_: self.config_requested.emit())
        menu.addAction(settings_action)
        menu.addSeparator()
        quit_action = QAction("Quit Jimmy", menu)
        quit_action.triggered.connect(lambda *_: self.quit_requested.emit())
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    @staticmethod
    def _make_icon() -> QIcon:
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        gradient = QRadialGradient(QPointF(30, 28), 32)
        gradient.setColorAt(0.0, QColor("#8EF3FF"))
        gradient.setColorAt(0.45, QColor("#6C8CFF"))
        gradient.setColorAt(0.8, QColor("#B85CFF"))
        gradient.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setBrush(gradient)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(3, 3, 58, 58)
        painter.end()
        return QIcon(pixmap)

    def _tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            # Respect hotkey-only opening; tray icon does not pop the UI.
            return

    # ------------------------------------------------------------------
    # Placement + open/close
    # ------------------------------------------------------------------
    def _target_rect(self, size: QSize) -> QRect:
        screen = QApplication.primaryScreen()
        if screen is None:
            return QRect(QPoint(0, 0), size)
        geo = screen.availableGeometry()
        x = geo.x() + (geo.width() - size.width()) // 2
        y = geo.y() + (geo.height() - size.height()) // 2
        return QRect(QPoint(x, y), size)

    def _place(self, size: QSize) -> None:
        self.setFixedSize(size)
        self.setGeometry(self._target_rect(size))

    def _set_view(self, expanded: bool) -> None:
        self._view = "expanded" if expanded else "pill"
        self.panel.setProperty("view", self._view)
        self.panel.style().unpolish(self.panel)
        self.panel.style().polish(self.panel)
        self.pill_widget.setVisible(not expanded)
        self.expanded_widget.setVisible(expanded)
        if expanded:
            self.panel_layout.setContentsMargins(18, 14, 18, 12)
            self.panel_layout.setSpacing(10)
        else:
            self.panel_layout.setContentsMargins(20, 10, 20, 10)
            self.panel_layout.setSpacing(7)
        self._place(EXPANDED if expanded else PILL)

    def _select(self, tab: str) -> None:
        self.stack.setCurrentIndex(_TABS[tab])
        for key, button in self._tabs.items():
            button.setChecked(key == tab)
        if tab == "chat":
            self._sync_bubble_widths(scroll=False)

    def _bring_front(self) -> None:
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        _raise_to_front(self)

    def show_pill(self) -> None:
        """Compact launcher: the default view on Ctrl + J."""
        self._set_view(False)
        self._bring_front()

    def show_expanded(self, tab: str | None = None) -> None:
        if tab:
            self._select(tab)
        self._set_view(True)
        self._bring_front()
        if self.stack.currentIndex() == _TABS["chat"]:
            QTimer.singleShot(60, self.input.setFocus)
        QTimer.singleShot(80, self._scroll_bottom)

    def show_chat(self) -> None:
        """Show the full chat window and focus the composer."""
        self.show_expanded("chat")

    def hide_chat(self) -> None:
        """Hide the window completely; Jimmy keeps running in the tray."""
        self.hide()

    def _hotkey_should_close(self) -> bool:
        """Only an actually focused Jimmy window closes on the hotkey."""
        return self.isVisible() and self.isActiveWindow() and not self.isMinimized()

    def toggle_chat(self) -> None:
        """Ctrl+J: open the pill; hide only when Jimmy is actually in front.

        A visible-but-unfocused window (behind a browser, minimised, or on
        another virtual desktop) must be brought forward, not shrunk or hidden.
        """
        if self._hotkey_should_close():
            self.hide_chat()
        elif self.isVisible():
            self._bring_front()
        else:
            self.show_pill()

    # Kept for the app's startup path.
    def show_window(self) -> None:
        self.show_chat()

    # ------------------------------------------------------------------
    # State + content
    # ------------------------------------------------------------------
    def set_state(self, state: str) -> None:
        self._state = state
        self.status_label.setText(_STATUS.get(state, "Ready"))

    def set_backend(self, text: str) -> None:
        self.backend_label.setText(text)
        if self.tray is not None:
            self.tray.setToolTip(f"Jimmy — {text}")

    def set_status_hint(self, text: str) -> None:
        self.hint_label.setText(text)

    # -- chat ----------------------------------------------------------
    def _bubble_width(self) -> int:
        viewport = self.chat_scroll.viewport().width()
        if viewport <= 1:
            viewport = EXPANDED.width() - 80
        return max(180, min(378, viewport - 46))

    def _sync_bubble_widths(self, scroll: bool = True) -> None:
        width = self._bubble_width()
        for index in range(self.chat_layout.count()):
            widget = self.chat_layout.itemAt(index).widget()
            if isinstance(widget, Bubble):
                widget.set_max_content_width(width)
        if scroll:
            self._scroll_bottom()

    def _add_bubble(self, bubble: Bubble, align_right: bool, scroll: bool = True) -> Bubble:
        bubble.set_max_content_width(self._bubble_width())
        alignment = (
            Qt.AlignmentFlag.AlignRight if align_right else Qt.AlignmentFlag.AlignLeft
        )
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, bubble, 0, alignment)
        if scroll:
            self._scroll_bottom()
        return bubble

    def load_history(self, messages: list[dict]) -> None:
        """Restore the previous conversation into the chat view."""
        self.clear_chat()
        for row in messages:
            role = (row.get("role") or "").strip()
            text = (row.get("text") or "").strip()
            if role not in ("user", "assistant") or not text:
                continue
            self._add_bubble(Bubble(role, text), role == "user", scroll=False)
        self._sync_bubble_widths(scroll=False)
        self._scroll_bottom()

    def add_user_message(self, text: str) -> None:
        self._add_bubble(Bubble("user", text), True)

    def begin_assistant(self) -> Bubble:
        self._stream_bubble = Bubble("assistant")
        self._stream_bubble.set_streaming(True)
        self._add_bubble(self._stream_bubble, False)
        return self._stream_bubble

    def append_answer(self, delta: str) -> None:
        if self._stream_bubble is None:
            self.begin_assistant()
        assert self._stream_bubble is not None
        self._stream_bubble.append(delta)
        self._scroll_bottom()

    def finish_answer(self, text: str | None = None) -> None:
        if self._stream_bubble is None:
            if text:
                self.add_assistant_message(text)
            return
        if text is not None:
            self._stream_bubble.set_markdown(text)
        self._stream_bubble.set_streaming(False)
        self._stream_bubble = None
        self._scroll_bottom()

    def add_assistant_message(self, text: str) -> None:
        self._add_bubble(Bubble("assistant", text), False)

    def set_sources(self, sources: list[dict]) -> None:
        if not sources:
            self._sources_html = ""
            self.sources_label.hide()
            return
        chunks = []
        for source in sources[:5]:
            url = (source.get("url") or "").strip()
            if not url:
                continue
            title = (source.get("title") or "").strip()
            domain = (source.get("domain") or urlparse(url).netloc).removeprefix("www.")
            chunks.append(
                f'<a href="{html.escape(url)}" title="{html.escape(title or domain)}">'
                f"{html.escape(domain)}</a>"
            )
        if not chunks:
            self._sources_html = ""
            self.sources_label.hide()
            return
        self._sources_html = (
            '<span style="color:#8D93A6;">Sources: </span>'
            + '<span style="color:#5A6072;"> · </span>'.join(chunks)
        )
        self.sources_label.setText(self._sources_html)
        self.sources_label.setVisible(True)
        self._scroll_bottom()

    def clear_chat(self) -> None:
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.set_sources([])
        self._stream_bubble = None

    # -- confirmation ---------------------------------------------------
    def show_confirm(self, hint: str) -> None:
        self._confirm_active = True
        self.confirm_label.setText(hint or "Are you sure?")
        self.confirm_frame.show()
        self._scroll_bottom()

    def hide_confirm(self) -> None:
        self._confirm_active = False
        self.confirm_frame.hide()

    @property
    def confirm_active(self) -> bool:
        return self._confirm_active

    # ------------------------------------------------------------------
    def _submit(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        self.text_submitted.emit(text)

    def _scroll_bottom(self) -> None:
        self._auto_scroll = True
        for delay in (0, 16, 60, 160):
            QTimer.singleShot(delay, self._pin_bottom)

    def _pin_bottom(self) -> None:
        bar = self.chat_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _on_scroll_range_changed(self, _minimum: int, _maximum: int) -> None:
        if self._auto_scroll:
            self._pin_bottom()

    def _on_scroll_value_changed(self, value: int) -> None:
        bar = self.chat_scroll.verticalScrollBar()
        self._auto_scroll = value >= bar.maximum() - 2

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._view != "expanded":
            return
        if not self._width_sync_pending:
            self._width_sync_pending = True
            QTimer.singleShot(80, self._sync_after_resize)

    def _sync_after_resize(self) -> None:
        self._width_sync_pending = False
        # Keep the user's place when they are reading older messages; if they
        # were at the bottom, let the range change pin the newest reply.
        self._sync_bubble_widths(scroll=False)

    # ------------------------------------------------------------------
    def closeEvent(self, event) -> None:  # noqa: N802
        if self._quitting:
            event.accept()
            return
        event.ignore()
        self.hide()
        if self.tray is not None and not self._tray_notice_shown:
            self._tray_notice_shown = True
            self.tray.showMessage(
                "Jimmy is still running",
                "Press Ctrl + J to open the chat.",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )

    def prepare_quit(self) -> None:
        self._quitting = True
        if self.tray is not None:
            self.tray.hide()
        self.close()

    def showMessage(self, title: str, body: str) -> None:  # noqa: N802
        if self.tray is not None:
            self.tray.showMessage(title, body, QSystemTrayIcon.MessageIcon.Information, 4000)

    def open_config(self) -> None:
        try:
            os.startfile(str(paths.config_path()))  # type: ignore[attr-defined]
        except Exception as exc:
            log.warning("could not open config: %s", exc)
