"""Settings and the in-window English conversation. Sense selection is configured separately from conversation."""
import threading
import urllib.error

from PySide6.QtCore import Qt, Signal, QRectF, QTimer, QEvent
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QFormLayout, QFrame, QLineEdit,
                               QCheckBox, QComboBox, QScrollArea, QSizePolicy, QTextEdit)

from api_profile import load_profile
import task_models
from desk_widgets import button, label, row
from learning import explain, validate_service
from speech import english_parts


def profile_path(desk):
    return desk.folder / "explanation.dpapi"


def read_service(desk):
    if desk.session_api is not None:
        return desk.session_api
    try:
        return load_profile(profile_path(desk))
    except FileNotFoundError:
        return None


def chat_service(desk, temporary=""):
    config = read_service(desk)
    if not config:
        return None
    settings = task_models.load_tasks(desk.folder) if desk.session_api is None else {}
    return task_models.select(config, settings, "text", temporary)


class TaskSettings(QWidget):
    """One editor for credentials and models. Nothing reaches disk until Save."""
    def __init__(self, desk):
        super().__init__()
        self.desk = desk
        self.profile = profile_path(desk)
        image_file = desk.folder / "vision.dpapi"
        self.dirty = self.removing = False
        self.notice = label("", "soft")
        self.notice.setWordWrap(True)
        try:
            text = read_service(desk)
            vision = load_profile(image_file) if image_file.exists() else None
            saved = task_models.load_tasks(desk.folder)
        except (OSError, ValueError):
            text = vision = None
            saved = {}
            self.notice.setText("无法解密已有配置，请检查 Windows 账户或重新填写。")
        separate = bool(vision and (not text or (vision[0], vision[2]) != (text[0], text[2])))
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        self.forget = button("清除配置", self.clear_profile, "quiet")
        official = button("填入 DeepSeek", self.deepseek, "quiet")
        self.preset = button("使用推荐组合", self.recommend, "softButton")
        follow = button("跟随文字问答", self.follow, "quiet")
        for action in (self.forget, official, self.preset, follow):
            action.setAutoDefault(False)
        box.addLayout(row(label("API 连接", "heading"), None, official, self.forget))
        form = QFormLayout()
        form.setSpacing(8)
        box.addLayout(form)
        self.endpoint, self.key = self.connection(form, text)
        self.separate = QCheckBox("图片问答使用独立接口和密钥")
        self.separate.setChecked(separate)
        form.addRow("", self.separate)
        self.image_url, self.image_key = self.connection(form, vision if separate else None, "图片")
        self.form = form
        self.separate.toggled.connect(self.update_image)
        box.addLayout(row(label("任务模型", "heading"), None, follow, self.preset))
        models = QFormLayout()
        models.setSpacing(8)
        box.addLayout(models)
        self.fields = {}
        for task in ("text", "read", "game", "image"):
            combo = QComboBox()
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.NoInsert)
            combo.lineEdit().setMaxLength(200)
            combo.setMinimumWidth(300)
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            combo.currentTextChanged.connect(self.changed)
            self.fields[task] = combo
            models.addRow(task_models.TASKS[task], combo)
        self.fast = QCheckBox("字幕选义关闭思考")
        self.fast.setToolTip("仅对 OfoxAI 的 DeepSeek Flash 1214 生效")
        self.fast.toggled.connect(self.changed)
        self.auto_sense = QCheckBox("字幕点词自动选义")
        self.auto_sense.setChecked(desk.opts["auto_sense"])
        self.auto_sense.setToolTip("发送选词、原句与候选释义，可能产生 API 费用。阅读选义开关在阅读设置中。")
        self.remember = QCheckBox("加密保存到本机")
        self.remember.setChecked(desk.session_api is None)
        self.remember.toggled.connect(self.changed)
        box.addLayout(row(self.auto_sense, None, self.fast, None, self.remember))
        box.addWidget(self.notice)
        box.addStretch()
        self.update_image()
        self.refresh_models()
        for task, combo in self.fields.items():
            cfg = (vision or text) if task == "image" else text
            if not cfg:
                continue
            if task == "text":
                value = task_models.options(cfg, saved if desk.session_api is None else {}, task)["default"]
            else:
                bound = saved.get("image_url" if task == "image" else "text_url") == cfg[0]
                value = saved["models"].get(task, "") if bound else ""
                if task == "image" and vision and not value and (separate or vision[1] != text[1]):
                    value = vision[1]
            combo.setEditText(value)
        self.fast.setChecked(bool(text and text[0] == saved.get("text_url") and saved.get("fast_game")))
        self.refresh_state()
        self.dirty = False

    def connection(self, form, config, prefix=""):
        endpoint = QLineEdit(config[0] if config else "")
        endpoint.setPlaceholderText("https://…/v1/chat/completions")
        key = QLineEdit(config[2] if config else "")
        key.setEchoMode(QLineEdit.Password)
        key.setPlaceholderText("本地免密服务可留空")
        form.addRow(prefix + "API 地址", endpoint)
        form.addRow(prefix + "API 密钥", key)
        def changed_address():
            if key.text():
                key.clear()
                self.notice.setText("接口地址已变更，已清空对应密钥，请重新填写。")
            self.refresh_models()
            self.changed()
        endpoint.textChanged.connect(changed_address)
        key.textChanged.connect(self.changed)
        return endpoint, key

    def update_image(self):
        separate = self.separate.isChecked()
        for widget in (self.image_url, self.image_key):
            self.form.setRowVisible(widget, separate)
        self.refresh_models()
        self.changed()

    def refresh_models(self):
        for task, combo in self.fields.items():
            url = self.image_url if task == "image" and self.separate.isChecked() else self.endpoint
            names = list(task_models.NAMES) if task_models.ofox(url.text().strip()) else []
            value = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(names)
            combo.setCurrentIndex(-1)
            combo.setEditText(value)
            combo.blockSignals(False)

    def refresh_state(self):
        remember = self.remember.isChecked()
        separate = self.separate.isChecked()
        ofox = task_models.ofox(self.endpoint.text().strip())
        self.separate.setEnabled(remember)
        self.image_key.setEnabled(remember)
        self.image_url.setEnabled(remember)
        self.preset.setEnabled(remember and ofox)
        self.fields["text"].lineEdit().setPlaceholderText("选择或填写模型 ID")
        for task in ("read", "game", "image"):
            combo = self.fields[task]
            combo.setEnabled(remember)
            independent = task == "image" and separate
            combo.lineEdit().setPlaceholderText("填写图片模型 ID" if independent else "跟随文字问答")
        game = self.fields["game"].currentText().strip() or self.fields["text"].currentText().strip()
        self.fast.setEnabled(remember and ofox and game == task_models.FLASH)
        if not self.notice.text().startswith("无法解密"):
            self.notice.setText("选义和图片模型留空时跟随文字问答。更换地址会清空对应密钥。" if remember
                                else "仅本次听写使用临时文字接口。阅读和图片仍使用本机保存的配置。")

    def changed(self):
        self.dirty = True
        self.removing = False
        self.refresh_state()

    def recommend(self):
        for task, combo in self.fields.items():
            if task == "image" and self.separate.isChecked() and not task_models.ofox(self.image_url.text().strip()):
                continue
            combo.setEditText(task_models.RECOMMENDED[task])
        self.fast.setChecked(True)

    def follow(self):
        for task in ("read", "game", "image"):
            if task != "image" or not self.separate.isChecked():
                self.fields[task].setEditText("")
        self.fast.setChecked(False)

    def deepseek(self):
        self.endpoint.setText("https://api.deepseek.com/chat/completions")
        self.fields["text"].setEditText("deepseek-flash")
        self.follow()
        self.key.setFocus()

    def clear_profile(self):
        self.endpoint.clear()
        self.key.clear()
        self.image_url.clear()
        self.image_key.clear()
        self.separate.setChecked(False)
        self.fields["text"].setEditText("")
        self.follow()
        self.removing = self.dirty = True
        self.notice.setText("保存后清除本机和当前会话的接口、密钥及任务模型。取消可放弃。")

    def commit(self):
        if not self.dirty:
            return True
        models = {k: c.currentText().strip() for k, c in self.fields.items()}
        text = [self.endpoint.text().strip(), models["text"], self.key.text().strip()]
        vision = ([self.image_url.text().strip(), models["image"], self.image_key.text().strip()]
                  if self.separate.isChecked() and self.remember.isChecked() else None)
        if self.removing:
            text = vision = None
        elif vision and not any(text):
            text = None
        try:
            for cfg in (text, vision):
                if cfg:
                    validate_service(*cfg)
            if any(any(c.isspace() for c in model) for model in models.values()):
                raise ValueError()
        except ValueError:
            self.notice.setText("请检查完整的接口地址、密钥和模型 ID。独立图片接口需填写图片模型。")
            return False
        if not self.removing and not self.remember.isChecked():
            self.desk.session_api = text
            return True
        try:
            task_models.save_settings(self.desk.folder, text, vision, models,
                                      self.fast.isEnabled() and self.fast.isChecked())
        except (OSError, ValueError):
            self.notice.setText("加密保存失败，请检查本机账户和文件占用。未写入明文。")
            return False
        self.desk.session_api = None
        return True


class QuestionBox(QTextEdit):
    submit = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
            if not event.isAutoRepeat():
                self.submit.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def set_active(self, value):
        frame = self.parentWidget()
        frame.setProperty("active", value)
        frame.style().unpolish(frame)
        frame.style().polish(frame)
        frame.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.set_active(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.set_active(False)


class ConversationIcon(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(88, 70)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#eaf6f1"))
        p.drawEllipse(QRectF(10, 2, 66, 66))
        p.setBrush(QColor("#a3dcc8"))
        p.drawRoundedRect(QRectF(34, 25, 39, 29), 9, 9)
        p.setBrush(QColor("#126f62"))
        path = QPainterPath()
        path.addRoundedRect(QRectF(12, 14, 48, 33), 10, 10)
        path.moveTo(34, 43)
        path.lineTo(21, 54)
        path.lineTo(22, 43)
        path.closeSubpath()
        path.setFillRule(Qt.WindingFill)
        p.drawPath(path.simplified())
        p.setPen(QPen(QColor("#effff7"), 2.6, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(24, 27, 47, 27)
        p.drawLine(24, 34, 38, 34)
        p.setPen(QPen(QColor("#e4a744"), 3, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(71, 7, 71, 17)
        p.drawLine(66, 12, 76, 12)


class Tutor(QWidget):
    finished = Signal(int, str, bool)

    def __init__(self, desk):
        super().__init__()
        self.desk = desk
        self.request_id = 0
        self.pending = None
        self.context = None
        self.turns = []
        self.bubbles = []
        self.finished.connect(self.done, Qt.QueuedConnection)
        self.setObjectName("paper")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("QWidget#paper{background:white; border:1px solid #dce5e3;border-radius:15px;}")
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(11)
        self.model = label("", "flag")
        self.model.setMaximumWidth(148)
        self.reset = button("＋ 新对话", self.clear, "quiet")
        box.addLayout(row(label("英语问答", "heading"), self.model, None, self.reset, gap=8))
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        box.addWidget(divider)
        self.empty = QWidget()
        empty = QVBoxLayout(self.empty)
        empty.setContentsMargins(0, 0, 0, 0)
        empty.setSpacing(8)
        empty.addStretch()
        empty.addWidget(ConversationIcon(), 0, Qt.AlignCenter)
        self.intro = label("想问问这句字幕？", "heading")
        empty.addWidget(self.intro, 0, Qt.AlignCenter)
        self.tip = label("", "soft")
        self.tip.setAlignment(Qt.AlignCenter)
        self.tip.setWordWrap(True)
        empty.addWidget(self.tip)
        self.setup = button("设置问答服务", lambda: desk.settings(api=True), "softButton")
        empty.addWidget(self.setup, 0, Qt.AlignCenter)
        empty.addStretch()
        box.addWidget(self.empty, 1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background:white;}")
        messages = QWidget()
        self.feed = QVBoxLayout(messages)
        self.feed.setContentsMargins(1, 4, 7, 5)
        self.feed.setSpacing(12)
        self.scroll.setWidget(messages)
        self.scroll.viewport().installEventFilter(self)
        self.scroll.hide()
        box.addWidget(self.scroll, 1)
        self.actions = [button(name, lambda _, i=i: self.preset(i), "prompt")
                        for i, name in enumerate(("讲解本句", "拆解语法", "重点词汇"))]
        self.read_aloud = button("▶ 朗读", self.read_english, "quiet", audio=True)
        self.read_aloud.setToolTip("朗读选中的英文，未选择时读最近回答中的英文")
        self.read_aloud.hide()
        box.addLayout(row(*self.actions, None, self.read_aloud, gap=5))
        frame = QFrame()
        frame.setObjectName("composer")
        compose = QVBoxLayout(frame)
        compose.setContentsMargins(10, 7, 9, 8)
        compose.setSpacing(4)
        self.input = QuestionBox()
        self.input.setAcceptRichText(False)
        self.input.setPlaceholderText("输入问题，或继续追问…")
        self.input.setFixedHeight(58)
        self.input.submit.connect(self.submit)
        self.input.textChanged.connect(self.typing)
        compose.addWidget(self.input)
        self.send = button("发送", self.submit, "submit")
        compose.addLayout(row(label("Enter 发送    Shift + Enter 换行", "soft"), None, self.send))
        box.addWidget(frame)
        self.refresh()

    def refresh(self):
        try:
            service = chat_service(self.desk)
            info = "在设置中填入接口和密钥，即可用当前字幕提问。"
        except (ValueError, OSError):
            service = None
            info = "无法读取问答配置，请在设置中重新填写。"
        self.configured = bool(service)
        name = service[1] if service else "未配置"
        self.model.setText(self.model.fontMetrics().elidedText(name, Qt.ElideRight, 128))
        self.model.setToolTip(name)
        self.tip.setText("选一个词了解用法，或在下方输入你的问题。" if service else info)
        self.setup.setVisible(not self.configured)
        self.update_actions()

    def reference(self):
        d = self.desk
        selected = d.surface if getattr(d, "example", None) == d.spoken and d.origin == d.example_source else ""
        return d.spoken, selected

    def update_actions(self):
        sentence, selected = self.reference()
        available = self.configured and not self.pending
        for action in self.actions:
            action.setEnabled(bool(sentence) and available)
        self.actions[2].setText("解释选词" if selected else "重点词汇")
        self.actions[2].setToolTip(selected)
        self.send.setEnabled(available and bool(self.input.toPlainText().strip()))
        self.reset.setEnabled(bool(self.bubbles or self.pending or self.input.toPlainText()))

    def typing(self):
        if self.input.toPlainText().strip() and self.configured:
            self.desk.freeze()
        self.update_actions()

    def preset(self, index):
        sentence, selected = self.reference()
        if sentence:
            self.submit(("讲解本句", "拆解这句话的语法结构，说明各部分的关系。",
                         f"解释「{selected}」在这里的用法，再给一个例句。" if selected else
                         "挑出本句的重点词汇和搭配，说明它们在这里的意思。")[index])

    def read_english(self):
        replies = [b for b in reversed(self.bubbles) if b.objectName() == "replyBody"]
        for text in [b.selectedText() for b in replies if b.hasSelectedText()] + [b.text() for b in replies]:
            english = english_parts(text)
            if english:
                self.desk.listen(english)
                break

    def bubble(self, text, role):
        item = label(text, role)
        item.setWordWrap(True)
        item.setTextInteractionFlags(Qt.TextSelectableByMouse)
        item.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.feed.addWidget(item, 0, Qt.AlignRight if role == "promptBubble" else Qt.AlignLeft)
        self.bubbles.append(item)
        if len(self.bubbles) > 90:
            old = self.bubbles.pop(0)
            self.feed.removeWidget(old)
            old.deleteLater()
        return item

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj == self.scroll.viewport():
            self.reflow()
        return super().eventFilter(obj, event)

    def reflow(self):
        # Measure at the actual bubble width. QLabel's natural width is often
        # much narrower than the viewport for a mixed Chinese/English question.
        width = max(1, self.scroll.viewport().width() - 8)
        for item in self.bubbles:
            item.ensurePolished()
            available = width
            if item.objectName() == "promptBubble":
                metrics = item.fontMetrics()
                natural = max(metrics.horizontalAdvance(s) for s in item.text().split("\n")) + 44
                available = min(natural, width)
            item.setFixedWidth(available)
            item.setFixedHeight(max(item.fontMetrics().height(), item.heightForWidth(available)))
        height = sum(b.height() for b in self.bubbles) + 12 * max(0, len(self.bubbles)-1) + 9
        self.scroll.widget().resize(width + 8, height)
        self.feed.activate()

    def bottom(self):
        self.reflow()
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def submit(self, question=None):
        if self.pending or not self.configured:
            return
        manual = not isinstance(question, str)
        if manual:
            question = self.input.toPlainText().strip()
        if not question:
            return
        try:
            service = chat_service(self.desk)
        except (ValueError, OSError):
            service = None
        if not service:
            self.clear(keep_input=True)
            self.refresh()
            return
        self.desk.freeze()
        sentence, selected = self.reference()
        context = (service[0], service[1], self.desk.example_source, sentence)
        self.empty.hide()
        self.scroll.show()
        if context != self.context:
            self.turns.clear()
            self.context = context
            if sentence:
                self.bubble(sentence, "quote")
        self.bubble(question, "promptBubble")
        waiting = self.bubble("正在回答…", "soft")
        self.request_id += 1
        number = self.request_id
        self.pending = (question, selected, waiting)
        if manual:
            self.input.clear()
        self.update_actions()
        QTimer.singleShot(0, self.bottom)
        args = (*service, sentence, selected, question, tuple(self.turns))

        def run():
            ok = False
            try:
                answer = explain(*args)
                ok = True
            except urllib.error.HTTPError as exc:
                answer = f"请求失败（HTTP {exc.code}），请检查账户余额、密钥和模型名称。"
            except (ValueError, KeyError, IndexError, TypeError):
                answer = "没有读到有效回答，请检查设置中的接口和模型名称。"
            except Exception:
                answer = "连接失败或请求超时，请检查网络后重试。"
            try:
                self.finished.emit(number, answer, ok)
            except RuntimeError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def done(self, number, text, ok):
        if number != self.request_id or not self.pending:
            return
        question, selected, waiting = self.pending
        self.pending = None
        if ok:
            self.turns.append((question, selected, text))
            self.turns = self.turns[-5:]
            if english_parts(text):
                self.read_aloud.show()
        elif not self.input.toPlainText():
            self.input.setPlainText(question)
        waiting.setObjectName("replyBody" if ok else "replyError")
        waiting.style().unpolish(waiting)
        waiting.style().polish(waiting)
        waiting.setText(text)
        self.reflow()
        self.update_actions()
        QTimer.singleShot(0, lambda: self.reveal_answer(number))

    def reveal_answer(self, number):
        if number != self.request_id:
            return
        bar = self.scroll.verticalScrollBar()
        question, answer = self.bubbles[-2:]
        # Leave the question in view and show the beginning of long responses.
        top = max(question.y()-5, answer.y()-self.scroll.viewport().height()//3)
        bar.setValue(max(bar.value(), top))

    def clear(self, *, keep_input=False):
        self.request_id += 1
        self.pending = self.context = None
        self.turns.clear()
        for bubble in self.bubbles:
            self.feed.removeWidget(bubble)
            bubble.deleteLater()
        self.bubbles.clear()
        self.read_aloud.hide()
        if not keep_input:
            self.input.clear()
        self.scroll.hide()
        self.empty.show()
        self.update_actions()
