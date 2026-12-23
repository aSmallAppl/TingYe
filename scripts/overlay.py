"""Fixed caption region, a small clickable control strip and in-place study mode."""
from html import escape

from desk_widgets import ClickPulse, FeedbackEdit

from PySide6.QtCore import Qt, Signal, QPoint, QPointF, QRect, QRectF, QTimer, QRegularExpression
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QPainter, QPainterPath,
                           QPen, QTextCursor, QTextLayout, QTextOption)
from PySide6.QtWidgets import QApplication, QWidget, QToolButton, QTextEdit, QToolTip

FLAGS = (Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint |
         Qt.WindowDoesNotAcceptFocus)
MIN_W, MIN_H = 310, 118
STRIP_W, STRIP_H = 72, 36
FONT_MIN, FONT_MAX = 16, 64
IDLE_MS = 10_000


def screen_for(rect):
    screens = QApplication.screens()
    return max(enumerate(screens), key=lambda pair: overlap(rect, pair[1].geometry()))


def overlap(a, b):
    common = a.intersected(b)
    return common.width() * common.height()


def bounded(rect, area):
    width = min(area.width(), max(MIN_W, rect.width()))
    height = min(area.height(), max(MIN_H, rect.height()))
    x = min(max(rect.x(), area.x()), area.right() - width + 1)
    y = min(max(rect.y(), area.y()), area.bottom() - height + 1)
    return QRect(x, y, width, height)


def region(options):
    screens = QApplication.screens()
    screen = screens[max(0, min(options["screen"], len(screens)-1))]
    area = screen.availableGeometry()
    saved = options.get("region")
    if isinstance(saved, list) and len(saved) == 4 and all(type(v) is int and abs(v) < 100000 for v in saved):
        x, y, w, h = saved
        rect = QRect(area.x()+x, area.y()+y, w, h)
    else:
        w, h = min(1000, round(area.width() * .60)), 162
        y = round((area.height()-h) * options.get("position", 69) / 100)
        rect = QRect(area.x()+(area.width()-w)//2, area.y()+y, w, h)
    return bounded(rect, area)


class Control(QToolButton):
    """Draw icons independently of installed symbol fonts and OS theme."""
    def __init__(self, parent, gear):
        super().__init__(parent)
        self.gear = gear
        self.setFixedSize(32, 32)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName("调整字幕区域" if gear else "切换学习模式")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        active = self.parent().mode == ("edit" if self.gear else "study")
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#83e3c4") if active else QColor(42, 79, 85, 250) if self.underMouse()
                   else QColor(21, 42, 48, 215))
        p.drawRoundedRect(QRectF(0, 0, 32, 32), 9, 9)
        color = QColor("#123730" if active else "#e6f3f2")
        p.setPen(QPen(color, 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.translate(16, 16)
        if self.gear:
            p.drawEllipse(QPointF(), 6.7, 6.7)
            p.drawEllipse(QPointF(), 2.6, 2.6)
            p.setPen(QPen(color, 2.6, Qt.SolidLine, Qt.RoundCap))
            for _ in range(8):
                p.drawLine(QPointF(0, -6.8), QPointF(0, -8.5))
                p.rotate(45)
        else:
            for direction in (-1, 1):
                path = QPainterPath(QPointF(0, -5))
                path.quadTo(4*direction, -8, 9*direction, -6)
                path.lineTo(9*direction, 6)
                path.quadTo(4*direction, 4, 0, 7)
                path.closeSubpath()
                p.drawPath(path)


class Transcript(FeedbackEdit):
    picked = Signal(str, QPoint, str, str, bool, object)
    replay = Signal(str, object)
    pronounce = Signal(str)
    word_pattern = QRegularExpression(r"\p{L}+(?:['’\-]\p{L}+)*")

    def __init__(self, parent):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.levels = {}
        self.setToolTip("点时间重播，左键查词并收藏，右键听发音")
        self.setFrameShape(QTextEdit.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setStyleSheet("""
            QTextEdit {background: transparent; color:#f6faf9; border:0;
                selection-background-color:#ffc878; selection-color:#122f36;}
            QScrollBar:vertical {width:6px; background:#27434b; border-radius:3px;}
            QScrollBar::handle:vertical {background:#82dac1; min-height:18px; border-radius:3px;}
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
        """)
        self.viewport().setCursor(Qt.IBeamCursor)

    def fill(self, entries, size):
        # Snapshot in chronological order. New recognition must never move this scrollbar.
        self.entries = entries
        self.size_px = size
        self.text_offsets = []
        rows = []
        for entry in entries:
            _, final, text, stamp, _ = entry[:5]
            mark = stamp if final else stamp + " · 临时"
            self.text_offsets.append(len(mark) + 4)
            rows.append(f'<p style="margin:0 0 10px 0"><span style="font-family:Segoe UI Symbol;'
                        f'font-size:16px;color:#96e9cb">▶</span>&nbsp;<span style="font-size:13px;'
                        f'color:#81d7c0">{escape(mark)}</span>&nbsp;&nbsp;'
                        f'<span style="font-family:Segoe UI;font-size:{size}px;'
                        f'color:#f7f9f7">{escape(text)}</span></p>')
        self.setHtml("".join(rows) or '<p style="color:#c0d7d8">还没有台词，点击书本返回实时字幕。</p>')
        marks = []
        if self.levels:
            for i, start in enumerate(self.text_offsets):
                block = self.document().findBlockByNumber(i)
                matches = self.word_pattern.globalMatch(block.text(), start)
                while matches.hasNext():
                    m = matches.next()
                    state = self.levels.get(m.captured().lower().replace("’", "'"))
                    if state not in ("new", "learning", "consolidating"):
                        continue
                    mark = QTextEdit.ExtraSelection()
                    mark.cursor = QTextCursor(block)
                    mark.cursor.setPosition(block.position()+m.capturedStart())
                    mark.cursor.setPosition(block.position()+m.capturedEnd(), QTextCursor.KeepAnchor)
                    if state == "new":
                        mark.format.setFontUnderline(True)
                        mark.format.setUnderlineColor(QColor("#ff9982"))
                    else:
                        mark.format.setBackground(QColor(235,181,64,72))
                    marks.append(mark)
        self.setExtraSelections(marks)
        self.moveCursor(QTextCursor.End)
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def change_size(self, size):
        if size == self.size_px:
            return
        bar = self.verticalScrollBar()
        progress = bar.value() / bar.maximum() if bar.maximum() else 1
        self.fill(self.entries, size)
        bar.setValue(round(progress * bar.maximum()))

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() not in (Qt.LeftButton, Qt.RightButton):
            return
        cursor = self.textCursor()
        clicked = not cursor.hasSelection() or event.button() == Qt.RightButton
        if clicked:
            # A nearest-cursor lookup would save the last word on clicks in empty space.
            pos = event.position() + QPointF(self.horizontalScrollBar().value(),
                                            self.verticalScrollBar().value())
            hit = self.document().documentLayout().hitTest(pos, Qt.ExactHit)
            if hit < 0:
                return
            cursor.setPosition(hit)
        block = cursor.block()
        index = block.blockNumber()
        if index >= len(self.entries):
            return
        entry = self.entries[index]
        clip = entry[5] if len(entry) > 5 else None
        if clicked and cursor.positionInBlock() < self.text_offsets[index] - 2:
            cursor.setPosition(block.position())
            cursor.setPosition(block.position() + self.text_offsets[index] - 2, QTextCursor.KeepAnchor)
            self.flash(cursor, audio=True)
            self.replay.emit(entry[2], clip)
            return
        if cursor.selectionStart() < block.position() + self.text_offsets[index]:
            return
        if clicked:
            matches = self.word_pattern.globalMatch(block.text(), self.text_offsets[index])
            while matches.hasNext():
                match = matches.next()
                if match.capturedStart() <= cursor.positionInBlock() < match.capturedEnd():
                    cursor.setPosition(block.position() + match.capturedStart())
                    cursor.setPosition(block.position() + match.capturedEnd(), QTextCursor.KeepAnchor)
                    break
            else:
                return
            self.setTextCursor(cursor)
        text = cursor.selectedText().strip()
        if text and "\u2029" not in text and len(text) <= 100 and any(c.isalpha() for c in text):
            self.flash(cursor, audio=event.button() == Qt.RightButton)
            if event.button() == Qt.RightButton:
                self.pronounce.emit(text)
                return
            self.picked.emit(text, event.globalPosition().toPoint(), entry[2], entry[4], clicked, clip)


class FontBar(QWidget):
    """Edit just one of the two font sizes at a time, without taking keyboard focus."""
    changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setStyleSheet("""
            QToolButton {background:#173b42; color:#e6f6f4; border:none;
                         border-radius:8px; font:600 13px "Microsoft YaHei UI";}
            QToolButton:hover {background:#2b555b;}
            QToolButton:checked {background:#83e3c4; color:#123730;}
            QToolButton:pressed {background:#4cb598; color:#102f31;}
            QToolButton:disabled {color:#769696;}
        """)
        self.tabs = {}
        for key, name in (("size", "播放字号"), ("study_size", "学习字号")):
            tab = self.make_button(name)
            tab.setCheckable(True)
            tab.clicked.connect(lambda _, k=key: self.select(k))
            self.tabs[key] = tab
        self.minus = self.make_button("减小字号", "−")
        self.plus = self.make_button("增大字号", "+")
        for button, step in ((self.minus, -1), (self.plus, 1)):
            button.setAutoRepeat(True)
            button.clicked.connect(lambda _, n=step: self.adjust(n))
        self.hide()

    def make_button(self, name, text=""):
        button = QToolButton(self)
        button.setAccessibleName(name)
        button.setToolTip(name)
        button.setText(text)
        button.setCursor(Qt.PointingHandCursor)
        button.setFocusPolicy(Qt.NoFocus)
        return button

    def start(self, options, study):
        self.values = {key: options[key] for key in self.tabs}
        self.key = "study_size" if study else "size"

    def select(self, key):
        self.key = key
        self.changed.emit()

    def adjust(self, step):
        self.values[self.key] = max(FONT_MIN, min(FONT_MAX, self.values[self.key] + step))
        self.changed.emit()

    def refresh(self):
        compact = self.parent().width() < 400
        width = 64 if compact else 105
        x = 0
        for key, tab in self.tabs.items():
            name = tab.accessibleName()
            tab.setText(f"{name[:2] if compact else name}  {self.values[key]}")
            tab.setChecked(key == self.key)
            tab.setGeometry(x, 0, width, 32)
            x += width + 4
        for button in (self.minus, self.plus):
            button.setGeometry(x, 0, 32, 32)
            x += 36
        self.minus.setEnabled(self.values[self.key] > FONT_MIN)
        self.plus.setEnabled(self.values[self.key] < FONT_MAX)
        self.setGeometry(10, 10, x-4, 32)


class Surface(QWidget):
    """Only this window accepts input. In live mode it covers just the two buttons."""
    def __init__(self, owner):
        super().__init__(None, FLAGS)
        self.owner = owner
        self.mode = "live"
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.drag = None
        self.reader = Transcript(self)
        self.reader.hide()
        self.fonts = FontBar(self)
        self.fonts.changed.connect(self.preview_font)
        self.gear, self.book = Control(self, True), Control(self, False)
        self.gear.clicked.connect(owner.toggle_edit)
        self.book.clicked.connect(owner.studyRequested.emit)
        self.reader.picked.connect(owner.picked.emit)
        self.update_tips()
        self.unread = 0

    def update_tips(self):
        self.gear.setToolTip("保存并退出调整" if self.mode == "edit" else "调整位置、大小和字号")
        self.book.setToolTip("返回实时字幕" if self.mode == "study" else "学习模式   Ctrl + Alt + L")

    def show_reader(self):
        return self.mode == "study" or (self.mode == "edit" and self.fonts.key == "study_size")

    def preview_font(self):
        self.fonts.refresh()
        self.sync_reader()
        if self.show_reader():
            text = self.owner.text.strip() or "Lead the way."
            self.reader.fill([(0, True, text, "示例", "")], self.fonts.values["study_size"])
        self.owner.layout_text()
        self.update()

    def sync_reader(self):
        if self.show_reader():
            self.reader.setGeometry(13, 49, self.width()-25, self.height()-58)
            self.reader.setAttribute(Qt.WA_TransparentForMouseEvents, self.mode == "edit")
        self.reader.setVisible(self.show_reader())

    def sync(self):
        target = self.owner.geometry()
        if self.mode == "live":
            target = QRect(target.right()-STRIP_W-7, target.top()+8, STRIP_W, STRIP_H)
        self.setGeometry(target)
        x, y = (0, 0) if self.mode == "live" else (self.width()-STRIP_W-8, 8)
        self.book.move(x+2, y+2)
        self.gear.move(x+38, y+2)
        if self.mode == "edit":
            self.fonts.refresh()
        self.fonts.setVisible(self.mode == "edit")
        self.sync_reader()
        self.update()

    def paintEvent(self, event):
        if self.mode == "live":
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.mode == "edit":
            # Fully transparent pixels in a Windows layered window pass clicks through.
            p.fillRect(self.rect(), QColor(0, 0, 0, 1))
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(QColor(12, 32, 40, 246 if self.show_reader() else 48))
        p.setPen(QPen(QColor("#71d8bd"), 1.5))
        p.drawRoundedRect(rect, 13, 13)
        p.setPen(QColor("#a5ebd8"))
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(13)
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        if self.mode == "edit":
            start = self.fonts.geometry().right() + 15
            space = self.book.x() - start - 8
            header = f"{self.width()} × {self.height()}"
            if space > 270:
                header += "    拖动移动 · 拉边缩放"
            if space >= p.fontMetrics().horizontalAdvance(header):
                p.fillRect(QRect(start-5, 10, space+5, 32), QColor(11, 37, 41, 215))
                p.drawText(QRect(start, 8, space, 36), Qt.AlignVCenter | Qt.AlignLeft, header)
            for x, y in [(self.width()//2, 2), (self.width()//2, self.height()-3),
                         (2, self.height()//2), (self.width()-3, self.height()//2)]:
                p.setPen(QPen(QColor("#9bf3d7"), 4, Qt.SolidLine, Qt.RoundCap))
                dx, dy = (12, 0) if x == self.width()//2 else (0, 10)
                p.drawLine(x-dx, y-dy, x+dx, y+dy)
            return
        header = "学习    点词收藏 · 右键听词"
        if self.unread:
            header = f"学习    +{self.unread} 句   ·   点书本回到最新"
        p.setPen(QColor("#325259"))
        p.drawLine(16, 46, self.width()-16, 46)
        p.setPen(QColor("#adf2dd"))
        p.drawText(QRect(19, 8, self.width()-105, 36), Qt.AlignVCenter | Qt.AlignLeft, header)

    def edges(self, point):
        x, y = point.x(), point.y()
        horiz = -1 if x < 10 else 1 if x >= self.width()-10 else 0
        vert = -1 if y < 10 else 1 if y >= self.height()-10 else 0
        return horiz, vert

    def mousePressEvent(self, event):
        if self.mode == "edit" and event.button() == Qt.LeftButton:
            self.drag = (event.globalPosition().toPoint(), self.geometry(),
                         self.edges(event.position().toPoint()))
            event.accept()

    def mouseMoveEvent(self, event):
        if self.mode != "edit":
            return
        if not self.drag:
            x, y = self.edges(event.position().toPoint())
            cursor = (Qt.SizeFDiagCursor if x == y else Qt.SizeBDiagCursor) if x and y else (
                Qt.SizeHorCursor if x else Qt.SizeVerCursor if y else Qt.SizeAllCursor)
            self.setCursor(cursor)
            return
        origin, start, (hx, vy) = self.drag
        delta = event.globalPosition().toPoint() - origin
        rect = QRect(start)
        if not (hx or vy):
            rect.translate(delta)
        else:
            area = screen_for(start)[1].availableGeometry()
            if hx == -1:
                rect.setLeft(max(area.left(), min(start.left()+delta.x(), start.right()-MIN_W+1)))
            elif hx == 1:
                rect.setRight(min(area.right(), max(start.right()+delta.x(), start.left()+MIN_W-1)))
            if vy == -1:
                rect.setTop(max(area.top(), min(start.top()+delta.y(), start.bottom()-MIN_H+1)))
            elif vy == 1:
                rect.setBottom(min(area.bottom(), max(start.bottom()+delta.y(), start.top()+MIN_H-1)))
        self.owner.place(rect)

    def mouseReleaseEvent(self, event):
        if self.drag and event.button() == Qt.LeftButton:
            self.drag = None
            self.owner.snap()

    def wheelEvent(self, event):
        if self.mode == "study":
            bar = self.reader.verticalScrollBar()
            delta = event.pixelDelta().y() or event.angleDelta().y() * .55
            bar.setValue(bar.value() - round(delta))
            event.accept()


class Overlay(QWidget):
    studyRequested = Signal()
    picked = Signal(str, QPoint, str, str, bool, object)
    saved = Signal(int, list, dict)

    def __init__(self, preview=False):
        super().__init__(None, FLAGS | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.expiry = QTimer(self, singleShot=True)
        self.expiry.setTimerType(Qt.PreciseTimer)
        self.expiry.timeout.connect(self.hide)
        self.pulse = ClickPulse(self)
        self.preview = preview
        self.text, self.options, self.draft = "", {}, False
        self.layer = Surface(self) if not preview else None
        self.path = QPainterPath()

    @property
    def mode(self):
        return self.layer.mode if self.layer else "live"

    def voice_activity(self):
        # Voice alone can extend a visible caption, but only new text wakes a hidden one.
        if not self.preview and self.mode == "live" and self.isVisible():
            self.expiry.start(IDLE_MS)

    def place(self, rect):
        self.setGeometry(rect)
        if self.layer:
            self.layer.sync()
        self.layout_text()

    def snap(self):
        index, screen = screen_for(self.geometry())
        area = screen.availableGeometry()
        rect = bounded(self.geometry(), area)
        self.place(rect)
        return index, [rect.x()-area.x(), rect.y()-area.y(), rect.width(), rect.height()]

    def toggle_edit(self):
        if self.mode == "edit":
            index, coords = self.snap()
            sizes = self.layer.fonts.values
            self.options.update(screen=index, region=coords, **sizes)
            self.saved.emit(index, coords, sizes)
            self.switch("live")
        else:
            self.layer.fonts.start(self.options, self.mode == "study")
            self.switch("edit")
            self.layer.preview_font()

    def switch(self, mode):
        self.expiry.stop()
        if mode == "live":
            self.layer.reader.entries = []
            self.layer.reader.clear()
        self.layer.drag = None
        self.layer.mode = mode
        self.layer.unsetCursor()
        self.layer.unread = 0
        self.layer.sync()
        self.layer.update_tips()
        self.layout_text()
        self.layer.raise_()
        QToolTip.hideText()
        self.voice_activity()

    def study(self, entries):
        if self.mode == "edit":
            self.toggle_edit()
        if self.mode == "study":
            self.switch("live")
            return
        self.switch("study")
        self.layer.reader.fill(entries, self.options["study_size"])

    def hideEvent(self, event):
        self.expiry.stop()
        if self.layer:
            self.layer.hide()
            self.layer.drag = None
            self.layer.mode = "live"
            self.layer.update_tips()
            self.layer.unsetCursor()
            self.layer.reader.clear()
            QToolTip.hideText()
            self.layer.reader.entries = []
        super().hideEvent(event)

    def display(self, text, options, draft=False):
        self.expiry.stop()
        self.text, self.options, self.draft = text, dict(options), draft
        if self.mode != "edit":
            self.place(region(options))
            if self.mode == "study":
                self.layer.reader.change_size(options["study_size"])
        else:
            self.layout_text()
        if not self.isVisible():
            self.show()
        if self.layer and not self.layer.isVisible():
            self.layer.setAttribute(Qt.WA_DontShowOnScreen, self.testAttribute(Qt.WA_DontShowOnScreen))
            self.layer.show()
            self.layer.raise_()
        if self.preview:
            self.expiry.start(3000)
        else:
            self.voice_activity()

    def layout_text(self):
        self.path = QPainterPath()
        self.update()
        if not self.options or (self.layer and self.layer.show_reader()):
            return
        # Keep the same text rectangle while dragging, in preview and after saving.
        top, width = 46, self.width()-28
        height = self.height()-top-8
        text = self.text.strip() or ("Lead the way." if self.mode == "edit" else "")
        if not text:
            return
        font = QFont("Segoe UI")
        font.setWeight(QFont.DemiBold)
        wrap = QTextOption()
        wrap.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        requested = self.layer.fonts.values["size"] if self.mode == "edit" else self.options["size"]
        for size in range(max(FONT_MIN, min(FONT_MAX, requested)), FONT_MIN-1, -1):
            font.setPixelSize(size)
            fm = QFontMetrics(font)
            layout = QTextLayout(text, font)
            layout.setTextOption(wrap)
            layout.beginLayout()
            lines = []
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(width-6)
                lines.append(text[line.textStart():line.textStart()+line.textLength()].strip())
            layout.endLayout()
            capacity = max(1, height // fm.height())
            if len(lines) <= capacity and fm.height() <= height:
                break
        if len(lines) > capacity:
            lines = lines[-capacity:]
            lines[0] = fm.elidedText("… " + lines[0], Qt.ElideRight, width)
        y = max(top, (self.height() - fm.height()*len(lines))/2) + fm.ascent()
        for line in lines:
            self.path.addText(QPointF((self.width()-fm.horizontalAdvance(line))/2, y), font, line)
            y += fm.height()

    def paintEvent(self, event):
        if (self.layer and self.layer.show_reader()) or (self.mode == "live" and not self.text):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        alpha = round(self.options.get("opacity", 68)*2.55)
        p.setBrush(QColor(7, 18, 24, alpha))
        p.drawRoundedRect(self.rect(), 12, 12)
        p.setClipRect(self.rect().adjusted(4, 4, -4, -4))
        p.strokePath(self.path, QPen(QColor(0, 0, 0, 210), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.fillPath(self.path, QColor("#c6ddd9" if self.draft else "#ffffff"))
        p.end()
        self.pulse.draw(self, self.rect(), "#53ebc9", 12, fill=False)
