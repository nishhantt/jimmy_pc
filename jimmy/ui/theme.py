"""Visual language for Jimmy: Porcelain — light matte, cobalt."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase

DESK = "#D8D4CD"
DESK_2 = "#BDB8B0"
SURFACE = "#F5F3EF"
SURFACE_2 = "#EEEBE6"
RAISED = "#FFFFFF"
RAISED_2 = "#F7F5F1"
LINE = "#E2DED7"
FG = "#1C1B19"
MUTED = "#6D6962"
FAINT = "#A39E96"
ACCENT = "#2E49D6"
ON_ACCENT = "#FFFFFF"
WARN = "#B5531C"
ON_WARN = "#FFFFFF"

BG = QColor(SURFACE)
TEXT = FG

QSS = """
QWidget {
    font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif;
    color: #1C1B19;
    background: transparent;
    font-size: 13px;
}
QFrame#Panel {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #E8EAF4,
        stop:0.25 #F5F3EF,
        stop:1 #EEEBE6);
    border: 1px solid #D0CCC5;
    border-radius: 20px;
}
QFrame#Divider {
    background: #E2DED7;
    border: none;
}
QLabel {
    background: transparent;
    font-size: 13px;
}
QLabel#Mark {
    background: #2E49D6;
    color: #FFFFFF;
    border-radius: 10px;
    font-size: 16px;
    font-weight: 700;
}
QLabel#Name {
    color: #1C1B19;
    font-size: 16px;
    font-weight: 600;
}
QLabel#Status {
    color: #6D6962;
    font-size: 12px;
}
QLabel#Backend {
    color: #A39E96;
    font-size: 11px;
}
QLabel#Sources {
    color: #6D6962;
    font-size: 11px;
}
QLabel#Muted {
    color: #6D6962;
    font-size: 12px;
}
QLabel#Day {
    color: #A39E96;
    font-size: 11px;
}
QLabel#SectionLabel {
    color: #6D6962;
    font-size: 12px;
    font-weight: 500;
}
QPushButton {
    background: transparent;
    border: none;
    border-radius: 10px;
    padding: 0;
    color: #6D6962;
    font-size: 12px;
}
QPushButton#IconBtn {
    background: transparent;
    border: none;
    border-radius: 8px;
    color: #6D6962;
    padding: 0;
}
QPushButton#IconBtn:hover {
    background: #FFFFFF;
}
QPushButton#IconBtn:checked {
    background: transparent;
}
QPushButton#Tab {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 0;
    min-height: 38px;
}
QPushButton#Tab:hover {
    background: transparent;
}
QPushButton#Tab:checked {
    border-bottom: 2px solid #1C1B19;
}
QLabel#TabTitle {
    color: #6D6962;
    font-size: 13px;
    font-weight: 500;
}
QLabel#TabCount {
    color: #A39E96;
    font-size: 11px;
}
QFrame#TabDot {
    background: #2E49D6;
    border-radius: 3px;
}
QFrame#Bubble {
    background: transparent;
    border: none;
    border-radius: 16px;
}
QFrame#Bubble[role="user"] {
    background: #F7F5F1;
    border: none;
    border-radius: 16px;
    border-bottom-right-radius: 5px;
}
QLabel#BubbleText {
    font-size: 14px;
}
QLabel#RoleTag {
    color: #A39E96;
    font-size: 9px;
}
QFrame#Confirm {
    background: #F2E6DC;
    border: none;
    border-radius: 14px;
}
QLabel#ConfirmText {
    color: #B5531C;
    font-size: 12px;
}
QFrame#Approval {
    background: #F2E6DC;
    border: none;
    border-radius: 14px;
}
QLabel#ApprovalIcon {
    background: #B5531C;
    border-radius: 9px;
}
QLabel#ApprovalTitle {
    color: #1C1B19;
    font-size: 13px;
    font-weight: 600;
}
QLabel#ApprovalSub {
    color: #6D6962;
    font-size: 12px;
}
QLabel#ApprovalCmd {
    color: #6D6962;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px;
}
QPushButton#Quiet {
    background: #FFFFFF;
    border: none;
    border-radius: 10px;
    color: #1C1B19;
    font-size: 13px;
    font-weight: 500;
    min-height: 34px;
}
QPushButton#Quiet:hover {
    background: #F7F5F1;
}
QPushButton#Danger {
    background: #B5531C;
    border: none;
    border-radius: 10px;
    color: #FFFFFF;
    font-size: 13px;
    font-weight: 500;
    min-height: 34px;
}
QPushButton#Danger:hover {
    background: #C45D24;
}
QPushButton#Primary {
    background: #2E49D6;
    border: none;
    border-radius: 10px;
    color: #FFFFFF;
    font-size: 12px;
    font-weight: 500;
    padding: 0 11px;
    min-height: 30px;
}
QPushButton#Primary:hover {
    background: #3A55DD;
}
QPushButton#Primary:pressed {
    background: #263DB8;
}
QPushButton#Soft {
    background: #F7F5F1;
    border: none;
    border-radius: 10px;
    color: #1C1B19;
    font-size: 12px;
    font-weight: 500;
    padding: 0 11px;
    min-height: 30px;
}
QPushButton#Soft:hover {
    background: #EEEBE6;
}
QFrame#Workflow {
    background: #FFFFFF;
    border: none;
    border-radius: 16px;
}
QLabel#WorkflowTitle {
    color: #1C1B19;
    font-size: 16px;
    font-weight: 600;
}
QLabel#WorkflowSub {
    color: #6D6962;
    font-size: 12px;
}
QLabel#StepTitle {
    color: #1C1B19;
    font-size: 13px;
}
QLabel#StepTitle[state="pending"], QLabel#StepTitle[state="skip"] {
    color: #6D6962;
}
QLabel#StepTitle[state="active"] {
    color: #1C1B19;
    font-weight: 500;
}
QLabel#StepMeta {
    color: #6D6962;
    font-size: 12px;
}
QLabel#StepMeta[state="active"] {
    color: #2E49D6;
}
QPushButton#QuickAction {
    background: #FFFFFF;
    border: none;
    border-radius: 14px;
    padding: 0;
    text-align: left;
}
QPushButton#QuickAction:hover {
    background: #F7F5F1;
}
QPushButton#QuickAction:pressed {
    background: #EEEBE6;
}
QLabel#QuickName {
    color: #1C1B19;
    font-size: 13px;
    font-weight: 500;
}
QLabel#QuickHint {
    color: #6D6962;
    font-size: 11px;
}
QFrame#Device {
    background: #FFFFFF;
    border: none;
    border-radius: 14px;
}
QLabel#DeviceIcon {
    background: #D9DBEC;
    border-radius: 10px;
}
QLabel#DeviceName {
    color: #1C1B19;
    font-size: 13px;
    font-weight: 500;
}
QLabel#DeviceSub {
    color: #6D6962;
    font-size: 12px;
}
QLabel#Live {
    color: #6D6962;
    font-size: 12px;
}
QLabel#LiveDot {
    background: #2E49D6;
    border-radius: 3px;
}
QFrame#DropZone {
    background: transparent;
    border: 1px dashed #D2CEC6;
    border-radius: 14px;
}
QFrame#DropZone[over="true"] {
    background: #E3E6F5;
    border: 1px solid #2E49D6;
}
QLabel#DropTitle {
    color: #1C1B19;
    font-size: 13px;
    font-weight: 500;
}
QLabel#DropSub {
    color: #6D6962;
    font-size: 12px;
}
QFrame#FileList {
    background: #FFFFFF;
    border: none;
    border-radius: 14px;
}
QFrame#FileSep {
    background: #E2DED7;
    border: none;
}
QLabel#FileType {
    background: #F5F3EF;
    border-radius: 9px;
}
QLabel#FileName {
    color: #1C1B19;
    font-size: 13px;
}
QLabel#FileSub {
    color: #6D6962;
    font-size: 12px;
}
QPushButton#FileAction {
    background: transparent;
    border: none;
    border-radius: 8px;
    padding: 0;
}
QPushButton#FileAction:hover {
    background: #F7F5F1;
}
QFrame#ProgressTrack {
    background: #E2DED7;
    border: none;
    border-radius: 1px;
}
QFrame#ProgressFill {
    background: #2E49D6;
    border: none;
    border-radius: 1px;
}
QPushButton#LinkButton {
    background: transparent;
    border: none;
    border-radius: 0;
    color: #2E49D6;
    font-size: 12px;
    font-weight: 500;
    padding: 0;
}
QLabel#LinkLabel {
    color: #2E49D6;
    font-size: 13px;
    font-weight: 500;
}
QFrame#Typing {
    background: #FFFFFF;
    border: none;
    border-radius: 14px;
}
QLabel#TypingDot {
    background: #6D6962;
    border-radius: 2px;
}
QFrame#Composer {
    background: #EEEBE6;
    border: none;
    border-top: 1px solid #E2DED7;
}
QFrame#ComposerRow {
    background: #FFFFFF;
    border: 1px solid #E2DED7;
    border-radius: 14px;
}
QFrame#ComposerRow[focused="true"] {
    border: 1px solid #E2DED7;
}
QLineEdit#Prompt {
    background: transparent;
    border: none;
    padding: 0;
    color: #1C1B19;
    font-size: 14px;
    selection-background-color: #2E49D6;
    selection-color: #FFFFFF;
}
QPushButton#NotifyToggle {
    background: transparent;
    border: none;
    border-radius: 10px;
    padding: 0;
}
QPushButton#NotifyToggle:hover {
    background: #F7F5F1;
}
QLabel#NotifyLabel {
    color: #6D6962;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#Send {
    background: #2E49D6;
    border: none;
    border-radius: 10px;
    padding: 0;
}
QPushButton#Send:hover {
    background: #3A55DD;
}
QPushButton#Send:pressed {
    background: #263DB8;
}
QPushButton#Send:disabled {
    background: #B9C2EE;
}
QLabel#HintLine {
    color: #A39E96;
    font-size: 11px;
}
QFrame#Toast {
    background: #1C1B19;
    border: none;
    border-radius: 12px;
}
QLabel#ToastText {
    color: #F5F3EF;
    font-size: 13px;
    font-weight: 500;
}
QFrame#StepCard {
    background: #FFFFFF;
    border: 1px solid #E2DED7;
    border-radius: 14px;
}
QLabel#CardTitle {
    color: #6D6962;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#TaskMenu {
    background: #FFFFFF;
    border: 1px solid #E2DED7;
    border-radius: 10px;
    color: #6D6962;
    font-size: 16px;
    padding: 0;
}
QLineEdit {
    background: #FFFFFF;
    border: 1px solid #E2DED7;
    border-radius: 14px;
    padding: 8px 12px;
    color: #1C1B19;
    font-size: 14px;
    selection-background-color: #2E49D6;
    selection-color: #FFFFFF;
}
QCheckBox#Switch {
    color: #6D6962;
    font-size: 11px;
    spacing: 6px;
}
QCheckBox#Switch::indicator {
    width: 28px;
    height: 15px;
    border-radius: 7px;
    background: #E2DED7;
}
QCheckBox#Switch::indicator:checked {
    background: #2E49D6;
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
    margin: 0;
}
QScrollBar::handle:vertical {
    background: #D8D4CD;
    border-radius: 3px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover {
    background: #C6C1B9;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    background: none;
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}
QToolTip {
    background: #FFFFFF;
    color: #1C1B19;
    border: 1px solid #E2DED7;
    border-radius: 8px;
    padding: 6px 8px;
}
QMenu {
    background: #FFFFFF;
    color: #1C1B19;
    border: 1px solid #E2DED7;
    padding: 4px;
}
QMenu::item {
    border-radius: 6px;
    padding: 6px 12px;
}
QMenu::item:selected {
    background: #F7F5F1;
}
"""


def tune_fonts() -> None:
    """Prefer the modern Windows UI font when it exists."""
    families = set(QFontDatabase.families())
    for candidate in ("Segoe UI Variable Text", "Segoe UI"):
        if candidate in families:
            QFont.insertSubstitution("Segoe UI", candidate)
            break
