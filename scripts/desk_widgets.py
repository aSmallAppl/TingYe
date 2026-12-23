from PySide6.QtCore import Qt, Signal, QRectF, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QTextCursor, QPalette
from PySide6.QtWidgets import (QLabel, QPushButton, QTextEdit, QWidget, QFrame,
                               QVBoxLayout, QHBoxLayout)

STYLE = """
QWidget {color:#233d41; font:14px "Microsoft YaHei UI";}
QMainWindow,QDialog {background:#f2f5f4;}
QLabel {background:transparent;}
QFrame#paper {background:#ffffff;border:1px solid #dce5e3;border-radius:15px;}
QFrame#stage {background:#122f36;border-radius:17px;}
QLabel#brand {font-size:22px;font-weight:700;}
QLabel#heading {font-size:16px;font-weight:700;}
QLabel#soft {color:#687f82;font-size:13px;}
QLabel#fine {color:#88afae;font-size:13px;}
QLabel#flag {color:#167768;background:#e1f3ed;border-radius:11px;font-size:12px;padding:4px 10px;}
QLabel#term {font:600 26px "Segoe UI";color:#163b3f;}
QLabel#ipa {font:16px "Segoe UI";color:#147564;}
QPushButton,QComboBox,QLineEdit,QSpinBox {background:white; border:1px solid #d4dfdc;
  border-radius:8px; padding:7px 12px; min-height:20px;}
QComboBox {padding-right:24px;}
QComboBox QAbstractItemView {background:white;selection-background-color:#dff1ec;
  selection-color:#123c37;outline:0;}
QComboBox::drop-down {width:28px;border:0;}
QComboBox::down-arrow {image:url(__ARROW__);width:14px;height:14px;}
QSpinBox::up-button,QSpinBox::down-button {width:24px;border:0;background:#e5f0ef;}
QSpinBox::up-arrow {image:url(__UP__);width:11px;height:11px;}
QSpinBox::down-arrow {image:url(__ARROW__);width:11px;height:11px;}
QPushButton {font-weight:600;}
QPushButton:hover,QComboBox:hover,QLineEdit:focus,QSpinBox:focus {border-color:#399687;background:#f3fbf9;}
QPushButton:disabled,QComboBox:disabled {background:#eef3f1;color:#94a4a5;}
QPushButton#primary {background:#117365;color:white;border:1px solid #117365;}
QPushButton#primary:hover {background:#0b5c51;}
QPushButton#primary:disabled {background:#90b3ad;border-color:#90b3ad;}
QPushButton#danger {background:#fbece6;border-color:#f7dbce;color:#a84626;}
QPushButton#dark {background:#23454b;color:#d4ebe6;border-color:#386068;min-height:16px;
   font-size:13px;padding:5px 11px;}
QPushButton#dark:hover {background:#316067;}
QPushButton#softButton {background:#e4f3ee;color:#136c5e;border:0;padding:5px 11px;}
QPushButton#softButton:hover {background:#cfeae3;}
QPushButton#tab {border:0; color:#597174; background:transparent; padding:5px 12px;
  border-radius:8px; font-size:14px;}
QPushButton#tab:hover {background:#edf6f3; color:#116c60;}
QPushButton#tab:checked {background:#dff3ec;color:#0a6b5d;}
QPushButton#quiet {border:none; color:#507373; background:transparent; padding:4px 7px;
  font-size:13px;}
QPushButton#quiet:hover {background:#e7f4f0; color:#116c60;}
QPushButton#prompt {color:#1a655c; background:#f3faf7; border:1px solid #cce6df;
  font-size:13px; border-radius:14px; padding:4px 11px;}
QPushButton#prompt:hover {background:#e0f4ed; border-color:#87c8b8;}
QPushButton#prompt:disabled {color:#95a7a2; background:#f6f8f7; border-color:#e5eeeb;}
QLabel#promptBubble {background:#def3ec; color:#0e5047; border-radius:12px; padding:9px 13px;
  font-size:15px;}
QLabel#replyBody {font-size:15px; color:#183d42;}
QLabel#replyError {color:#a34628; background:#fff4eb; border-radius:9px; padding:9px;}
QLabel#quote {color:#5b7676; border-left:3px solid #9ad7c5; padding-left:9px;
  font:14px "Segoe UI";}
QFrame#composer {background:#f7faf9; border:1px solid #c3d9d4; border-radius:13px;}
QFrame#composer[active="true"] {border-color:#228b77; background:#fcfffe;}
QFrame#divider {background:#e5eeeb; border:none;}
QPushButton#submit {min-height:20px; padding:5px 16px; background:#117365;
  color:#ffffff; border:none; border-radius:9px;}
QPushButton#submit:hover {background:#0a5b50;}
QPushButton#submit:disabled {background:#b2cbc4; color:white;}
QTextEdit,QTextBrowser {background:transparent;border:0;selection-background-color:#bee9dd;
   selection-color:#143a39;font-size:15px;}
QTextEdit#caption {color:#fcfdf7;font-family:"Segoe UI";font-weight:600;
   selection-background-color:#f4c27f;selection-color:#173038;}
QListWidget {border:0;background:white;outline:0;}
QListWidget::item {padding:10px 8px;border-bottom:1px solid #edf2f1;border-radius:5px;}
QListWidget::item:hover {background:#f3f8f7;}
QListWidget::item:selected {background:#def1eb;color:#155f53;}
QCheckBox {spacing:7px;}
QCheckBox::indicator {width:16px;height:16px;border:1px solid #a2b7b4;border-radius:4px;background:white;}
QCheckBox::indicator:checked {image:url(__TICK__);background:#117365;border-color:#117365;}
QScrollBar:vertical {width:8px;background:transparent;}
QScrollBar::handle:vertical {background:#b5c9c7;min-height:18px;border-radius:4px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QToolTip {color:white;background:#18363c;padding:5px;border:0;}
"""


def style_app(app):
    from pathlib import Path
    app.setStyle("Fusion")
    palette = app.palette()
    for role, color in [(QPalette.Window, "#f2f5f4"), (QPalette.Base, "#ffffff"),
                        (QPalette.Button, "#ffffff"), (QPalette.Text, "#233d41"),
                        (QPalette.WindowText, "#233d41"), (QPalette.ButtonText, "#233d41"),
                        (QPalette.PlaceholderText, "#83989b")]:
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    folder = Path(__file__).resolve().parent
    sheet = STYLE
    for icon in ("arrow", "up", "tick"):
        sheet = sheet.replace("__"+icon.upper()+"__", '"' + (folder / (icon+".svg")).as_posix() + '"')
    app.setStyleSheet(sheet)


def label(text="", role=""):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    item.setObjectName(role)
    return item


class ClickPulse(QVariantAnimation):
    """Brief paint-only feedback. Repeated taps restart the same animation."""
    def __init__(self, target):
        super().__init__(target)
        self.setDuration(340)
        self.setStartValue(1.0)
        self.setEndValue(0.0)
        self.valueChanged.connect(lambda _: target.update())

    def restart(self):
        self.stop()
        self.start()
        self.parent().update()

    def draw(self, target, rect, color="#29bf9f", radius=7, *, fill=True):
        if self.state() != QVariantAnimation.State.Running:
            return
        amount = self.currentValue()
        tint = QColor(color)
        with QPainter(target) as p:
            p.setRenderHint(QPainter.Antialiasing)
            tint.setAlpha(round(210 * amount))
            p.setPen(QPen(tint, 1.6))
            tint.setAlpha(round(85 * amount))
            if fill:
                p.setBrush(tint)
            inset = 1 + amount * 1.5
            p.drawRoundedRect(QRectF(rect).adjusted(inset, inset, -inset, -inset), radius, radius)


class AudioButton(QPushButton):
    def __init__(self, title):
        super().__init__(title)
        self.pulse = ClickPulse(self)
        self.pressed.connect(self.pulse.restart)

    def paintEvent(self, event):
        super().paintEvent(event)
        self.pulse.draw(self, self.rect())


class FeedbackEdit(QTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.pulse = ClickPulse(self.viewport())
        self.textChanged.connect(self.pulse.stop)

    def flash(self, cursor, audio=False):
        # Keep the user's actual selection, scroll position and text formats intact.
        self.flash_cursor = QTextCursor(cursor)
        self.flash_color = "#53ebc9" if audio else "#ffedb2"
        self.pulse.restart()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.pulse.state() != QVariantAnimation.State.Running:
            return
        cursor = QTextCursor(self.flash_cursor)
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        cursor.setPosition(start)
        first = self.cursorRect(cursor)
        cursor.setPosition(end)
        last = self.cursorRect(cursor)
        if first.bottom() < last.top():
            cursor.setPosition(start)
            cursor.movePosition(QTextCursor.EndOfLine)
            last = self.cursorRect(cursor)
        rect = first.united(last).adjusted(-4, -2, 4, 2)
        self.pulse.draw(self.viewport(), rect, self.flash_color, 4)


def button(title, action, role="", *, audio=False):
    item = AudioButton(title) if audio else QPushButton(title)
    item.setObjectName(role)
    item.setCursor(Qt.PointingHandCursor)
    item.clicked.connect(action)
    return item


def row(*widgets, gap=10):
    layout = QHBoxLayout()
    layout.setSpacing(gap)
    for w in widgets:
        if w is None:
            layout.addStretch(1)
        elif isinstance(w, tuple):
            layout.addWidget(*w)
        else:
            layout.addWidget(w)
    return layout


def panel(role="paper", margin=18):
    frame = QFrame()
    frame.setObjectName(role)
    box = QVBoxLayout(frame)
    box.setSpacing(12)
    box.setContentsMargins(margin, margin, margin, margin)
    return frame, box


class Mark(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(42, 42)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#116d61"))
        p.drawRoundedRect(self.rect(), 13, 13)
        for i, h in enumerate((9, 18, 27, 14, 8)):
            p.setBrush(QColor("#ffce86" if i == 2 else "#e9fff7"))
            p.drawRoundedRect(QRectF(7.5 + 6*i, 21-h/2, 3.4, h), 1.7, 1.7)


class Meter(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(83, 22)
        self.bars = [0] * 16

    def feed(self, value):
        self.bars = self.bars[1:] + [min(1, value ** .5 * 1.5)]
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        for i, value in enumerate(self.bars):
            p.setBrush(QColor("#82e4c6" if value > .02 else "#5e8589"))
            h = 3 + 19*value
            p.drawRoundedRect(QRectF(2+i*5, 11-h/2, 3, h), 1.5, 1.5)


class Caption(FeedbackEdit):
    picked = Signal(str)
    held = Signal()

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setObjectName("caption")
        self.setMinimumHeight(90)
        self.viewport().setCursor(Qt.IBeamCursor)

    def mousePressEvent(self, event):
        self.held.emit()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() != Qt.LeftButton:
            return
        cursor = self.textCursor()
        if not cursor.hasSelection():
            cursor = self.cursorForPosition(event.position().toPoint())
            cursor.select(QTextCursor.WordUnderCursor)
            self.setTextCursor(cursor)
        if cursor.selectedText().strip():
            self.flash(cursor)
            self.picked.emit(cursor.selectedText().replace("\u2029", " "))
