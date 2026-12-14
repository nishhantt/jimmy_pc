"""Visual language for Jimmy: dark glass, cyan/violet glow."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase

BG = QColor(16, 18, 27, 247)
TEXT = "#EDEFF7"
MUTED = "#8D93A6"
ACCENT = "#6C8CFF"
CYAN = "#58E6FF"
PINK = "#FF6BD6"

QSS = """
QWidget {
    font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif;
    color: #EDEFF7;
    background: transparent;
}
QFrame#Panel {
    background-color: rgba(15, 17, 23, 0.97);
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-radius: 22px;
}
QFrame#Panel[view="expanded"] {
    border-radius: 18px;
}
QLabel {
    background: transparent;
    font-size: 13px;
}
QLabel#Name {
    font-size: 15px;
    font-weight: 600;
}
QLabel#Status {
    color: #8D93A6;
    font-size: 11px;
}
QLabel#Backend {
    color: #666C7E;
    font-size: 10px;
}
QLabel#Sources {
    color: #8D93A6;
    font-size: 11px;
}
QLabel#ConfirmText {
    font-size: 12px;
    color: #F4D6A8;
}
QPushButton {
    background: transparent;
    border: none;
    border-radius: 15px;
    padding: 7px 12px;
    color: #C9CDDA;
    font-size: 12px;
}
QPushButton:hover {
    background: rgba(255, 255, 255, 0.07);
}
QPushButton:pressed {
    background: rgba(255, 255, 255, 0.11);
}
QPushButton:disabled {
    color: #555A6A;
}
QPushButton#Mic {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #58E6FF, stop:0.55 #6C8CFF, stop:1 #FF6BD6);
    color: #0B0D13;
    font-weight: 600;
    padding: 7px 16px;
}
QPushButton#Mic:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #77EDFF, stop:0.55 #88A2FF, stop:1 #FF8BE0);
}
QPushButton#Primary {
    background: #3B82F6;
    color: #0B0D13;
    font-weight: 600;
    padding: 8px 18px;
}
QPushButton#Primary:hover {
    background: #4B90F7;
}
QPushButton#Ghost {
    background: rgba(255, 255, 255, 0.06);
    color: #C9CDDA;
    padding: 8px 16px;
}
QPushButton#Ghost:hover {
    background: rgba(255, 255, 255, 0.1);
}
QPushButton#Close {
    color: #7C8294;
    font-size: 15px;
    padding: 2px 8px;
    border-radius: 12px;
}
QPushButton#Close:hover {
    color: #FFFFFF;
    background: rgba(255, 255, 255, 0.08);
}
QLineEdit {
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 19px;
    padding: 9px 14px;
    color: #EDEFF7;
    font-size: 13px;
    selection-background-color: #4258A8;
}
QLineEdit:focus {
    border: 1px solid rgba(108, 140, 255, 0.55);
    background: rgba(255, 255, 255, 0.075);
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 6px;
    margin: 2px 0 2px 0;
}
QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.14);
    border-radius: 3px;
    min-height: 26px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(255, 255, 255, 0.24);
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    background: none;
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}
QFrame#Bubble {
    background: rgba(255, 255, 255, 0.052);
    border-radius: 17px;
}
QFrame#Bubble[role="user"] {
    background: rgba(108, 140, 255, 0.20);
    border: 1px solid rgba(108, 140, 255, 0.16);
}
QLabel#RoleTag {
    color: #7F8598;
    font-size: 9px;
    font-weight: 600;
}
QFrame#Confirm {
    background: rgba(255, 255, 255, 0.045);
    border: 1px solid rgba(255, 188, 101, 0.30);
    border-radius: 16px;
}
QPushButton#PillButton {
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 22px;
    color: #C9CDDA;
    font-size: 12px;
    padding: 0;
}
QPushButton#PillButton:hover {
    background: rgba(59, 130, 246, 0.22);
    border: 1px solid rgba(59, 130, 246, 0.45);
    color: #EDEFF7;
}
QPushButton#PillButton:pressed {
    background: rgba(59, 130, 246, 0.32);
    border: 1px solid rgba(59, 130, 246, 0.6);
}
QPushButton#Tab {
    color: #8D93A6;
    font-size: 11px;
    padding: 5px 10px;
    border-radius: 11px;
    border: 1px solid transparent;
}
QPushButton#Tab:hover {
    color: #EDEFF7;
    background: rgba(255, 255, 255, 0.06);
}
QPushButton#Tab:checked {
    color: #EDEFF7;
    background: rgba(59, 130, 246, 0.20);
    border: 1px solid rgba(59, 130, 246, 0.45);
}
QPushButton#TaskCard {
    background: rgba(255, 255, 255, 0.045);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 14px;
    color: #EDEFF7;
    font-size: 13px;
    padding: 10px 16px;
    text-align: left;
}
QPushButton#TaskCard:hover {
    background: rgba(59, 130, 246, 0.16);
    border: 1px solid rgba(59, 130, 246, 0.45);
}
QFrame#Card {
    background: rgba(255, 255, 255, 0.045);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 16px;
}
QFrame#ClipRow {
    background: rgba(255, 255, 255, 0.035);
    border: 1px solid rgba(255, 255, 255, 0.05);
    border-radius: 10px;
}
QLabel#CardTitle {
    color: #8D93A6;
    font-size: 10px;
    font-weight: 600;
}
QLabel#Muted {
    color: #8D93A6;
    font-size: 11px;
}
QCheckBox#Switch {
    color: #8D93A6;
    font-size: 11px;
    spacing: 6px;
}
QCheckBox#Switch::indicator {
    width: 28px;
    height: 15px;
    border-radius: 7px;
    background: rgba(255, 255, 255, 0.16);
}
QCheckBox#Switch::indicator:checked {
    background: #3B82F6;
}
QToolTip {
    background: #20232F;
    color: #EDEFF7;
    border: 1px solid rgba(255, 255, 255, 0.1);
    padding: 6px;
}
"""


def tune_fonts() -> None:
    """Prefer the modern Windows UI font when it exists."""
    families = set(QFontDatabase.families())
    for candidate in ("Segoe UI Variable Text", "Segoe UI"):
        if candidate in families:
            QFont.insertSubstitution("Segoe UI", candidate)
            break
