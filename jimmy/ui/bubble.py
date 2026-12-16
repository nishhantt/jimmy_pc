"""Chat bubbles with Markdown rendering and streaming updates."""
from __future__ import annotations

import html as html_lib
import math
import re

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget

_CITATION = re.compile(r"\[(\d+)\]")


def markdown_to_html(text: str) -> str:
    text = text or ""
    converted = ""
    try:
        import markdown as md

        converted = md.markdown(text, extensions=["sane_lists", "fenced_code", "nl2br"])
    except Exception:
        converted = html_lib.escape(text).replace("\n", "<br>")

    if not converted.strip():
        converted = html_lib.escape(text).replace("\n", "<br>")
    converted = converted.replace(
        "<a href=", '<a style="color:#2E49D6; text-decoration:none;" href='
    )
    converted = _CITATION.sub(
        r'<span style="color:#2E49D6;">[\1]</span>', converted
    )
    return f'<div style="color:#1C1B19;">{converted}</div>'


class Bubble(QFrame):
    def __init__(self, role: str, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.role = role
        self._raw = ""
        self._streaming = False
        self._max_content_width = 378
        self.setObjectName("Bubble")
        self.setProperty("role", role)
        self.setMaximumWidth(self._max_content_width + 32)

        layout = QVBoxLayout(self)
        if role == "user":
            layout.setContentsMargins(13, 15, 13, 15)
        else:
            layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.tag = QLabel("YOU" if role == "user" else "JIMMY")
        self.tag.setObjectName("RoleTag")
        self.tag.hide()

        self.content = QLabel()
        self.content.setObjectName("BubbleText")
        self.content.setWordWrap(True)
        self.content.setTextFormat(Qt.TextFormat.RichText)
        self.content.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.content.setOpenExternalLinks(True)
        self.content.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        layout.addWidget(self.content)

        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(55)
        self._flush_timer.timeout.connect(self._flush)

        if text:
            self.set_markdown(text)

    # ------------------------------------------------------------------
    def set_max_content_width(self, width: int) -> None:
        width = max(160, int(width))
        if width == self._max_content_width:
            return
        self._max_content_width = width
        self.setMaximumWidth(width + 32)
        self._render()

    def set_markdown(self, text: str) -> None:
        self._raw = text
        self._render()

    def append(self, delta: str) -> None:
        self._raw += delta
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def set_streaming(self, streaming: bool) -> None:
        self._streaming = streaming
        self._render()

    def text(self) -> str:
        return self._raw

    # ------------------------------------------------------------------
    def _flush(self) -> None:
        self._render()

    def _html(self) -> str:
        if not self._raw:
            return ""
        if self.role == "user":
            # User text is literal: never let it inject markup.
            body = html_lib.escape(self._raw).replace("\n", "<br>")
            body = f'<div style="color:#1C1B19;">{body}</div>'
        else:
            body = markdown_to_html(self._raw)
        if self._streaming:
            body += '<span style="color:#2E49D6;">&#9611;</span>'
        return body

    def _render(self) -> None:
        body = self._html()
        if not body:
            self.content.setVisible(False)
            self.content.setText("")
            self.content.setFixedSize(0, 0)
            self.updateGeometry()
            return

        self.content.setVisible(True)
        # Make sure the stylesheet font is applied before measuring, otherwise
        # the computed height is based on Qt's default font and text is clipped.
        self.content.ensurePolished()
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        doc.setDefaultFont(self.content.font())
        doc.setHtml(body)

        natural = max(1, int(math.ceil(doc.idealWidth())))
        width = max(48, min(self._max_content_width, natural + 2))
        doc.setTextWidth(width)
        height = max(1, int(math.ceil(doc.size().height())) + 4)

        # The document is only used for measuring; QLabel still needs the text.
        # Its size is pinned first so rich-text word wrap cannot collapse back
        # to a single clipped line.
        self.content.setFixedSize(width, height)
        self.content.setText(body)
        self.updateGeometry()

    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802
        # Styling (font size in particular) is applied on first show.
        self.content.ensurePolished()
        self._render()
        super().showEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            QTimer.singleShot(0, self._render)
        super().changeEvent(event)

    # ------------------------------------------------------------------
    def copy_text(self) -> None:
        from PySide6.QtGui import QGuiApplication

        QGuiApplication.clipboard().setText(self._raw)

