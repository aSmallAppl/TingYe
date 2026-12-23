"""Windows desktop client for the existing local transcription pipeline."""
from pathlib import Path
import json
import sqlite3
from html import escape
import sys

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT / ".runtime"
sys.path[:0] = [str(ROOT / name) for name in ("qt", "capture")]
from PySide6.QtCore import Qt, Signal, QTimer, QThread, QEvent
from PySide6.QtGui import QIcon, QShortcut, QKeySequence
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QFormLayout, QDialog, QDialogButtonBox, QCheckBox, QLineEdit, QTextEdit, QListWidget,
    QListWidgetItem, QComboBox, QSpinBox, QMessageBox, QSizePolicy, QInputDialog, QToolTip, QStackedWidget)

from desk_widgets import style_app, label, panel, row, button, Mark, Caption, Meter
from overlay import FONT_MIN, FONT_MAX, Overlay
from desktop_runtime import Hotkeys, Listener, sources
from learning import Book, Lexicon, auto_collect, clean, key
import oxford
import study_store
import subprocess
from tutor import Tutor, TaskSettings
from player import Player

DEFAULT = dict(auto_sense=True, size=30, study_size=23, position=69, opacity=68, region=[], screen=0, preview=True, review=True,
               context_review=False, study_marks=False, music_filter=True, profile=False, device="cuda",
               model="base.en", overlay=True, speed="1×")
JOINED = Qt.UserRole + 1
EXAMPLE = "Would you be so kind as to lead the way?"


def set_role(widget, role):
    widget.setObjectName(role)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def choice(names, selected):
    item = QComboBox()
    item.addItems(names)
    item.setCurrentText(selected)
    return item


class Settings(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setMinimumWidth(600)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(18)
        self.pages = QStackedWidget()
        self.tabs = []
        for i, title in enumerate(("悬浮字幕", "语音识别", "分任务模型")):
            tab = button(title, lambda _, n=i: self.select(n), "tab")
            tab.setCheckable(True)
            tab.setAutoDefault(False)
            self.tabs.append(tab)
        outer.addLayout(row(*self.tabs, None, gap=6))
        outer.addWidget(self.pages)
        self.box = self.form_page()
        opt = parent.opts
        self.fields = {}
        self.box.addRow(label("字幕样式", "heading"))
        screens = [f"{i+1}   {s.name()}   {s.geometry().width()} × {s.geometry().height()}"
                   for i, s in enumerate(QApplication.screens())]
        monitor = choice(screens, screens[min(opt["screen"], len(screens)-1)])
        self.box.addRow("所在屏幕", monitor)
        self.fields["screen"] = monitor.currentIndex
        for name, title, start, end, suffix in [
                ("size", "播放字号", FONT_MIN, FONT_MAX, " px"),
                ("study_size", "学习字号", FONT_MIN, FONT_MAX, " px"),
                ("opacity", "底色不透明度", 0, 100, " %")]:
            field = QSpinBox()
            field.setRange(start, end)
            field.setValue(opt[name])
            field.setSuffix(suffix)
            self.fields[name] = field.value
            self.box.addRow(title, field)
        marks = QCheckBox("学习模式标注生词与在学词")
        marks.setChecked(opt["study_marks"])
        self.fields["study_marks"] = marks.isChecked
        self.box.addRow(marks)
        self.reset = QCheckBox("恢复默认大小与位置")
        self.box.addRow(self.reset)
        self.box.addRow(label("点悬浮窗右上角的齿轮，可调整区域并预览两种字号。", "soft"))
        self.box.addRow(button("试放实时字幕", self.preview, "softButton"))
        self.box = self.form_page()
        self.box.addRow(label("识别选项 · 下次开始时生效", "heading"))
        for name, title, choices in [("model", "英语模型", ["base.en", "small.en"]),
                                      ("device", "计算设备", ["cuda", "cpu"])]:
            field = choice(choices, opt[name])
            self.fields[name] = field.currentText
            self.box.addRow(title, field)
        for name, title in [("preview", "边听边显示临时字幕"),
                            ("music_filter", "减少背景音乐引起的短词误报"),
                            ("review", "两阶段识别（实验） · 定稿前复听可疑字幕"),
                            ("context_review", "上下文复听（实验） · 连听相邻的 3–4 段原声"),
                            ("profile", "启用《重返未来：1999》专名提示")]:
            field = QCheckBox(title)
            if name == "music_filter":
                field.setToolTip("暂缓显示孤立的 the、you 等词。定稿时结合人声和识别评分过滤，可能漏掉很轻的短句。")
            if name == "review":
                field.setToolTip("只对部分定稿最多复听两次，可能稍晚定稿。临时字幕和原声不变。")
            if name == "context_review":
                field.setToolTip("先显示逐句字幕，空闲时再连听。悬浮窗可显示连听版，主窗口回看保留逐句原稿。")
            field.setChecked(opt[name])
            self.fields[name] = field.isChecked
            self.box.addRow(field)
        self.tasks = TaskSettings(parent)
        self.fields["auto_sense"] = self.tasks.auto_sense.isChecked
        self.pages.addWidget(self.tasks)
        self.select(0)
        actions = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        actions.button(QDialogButtonBox.Ok).setText("保存")
        actions.button(QDialogButtonBox.Ok).setObjectName("primary")
        actions.button(QDialogButtonBox.Cancel).setText("取消")
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        outer.addWidget(actions)
        self.sample = Overlay(preview=True)
        self.finished.connect(lambda _: self.sample.close())

    def form_page(self):
        page = QWidget()
        self.pages.addWidget(page)
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(13)
        return form

    def select(self, index):
        self.pages.setCurrentIndex(index)
        for i, tab in enumerate(self.tabs):
            tab.setChecked(i == index)

    def accept(self):
        if not self.tasks.commit():
            self.select(2)
            return
        if self.tasks.dirty:
            self.parent().chat.clear(keep_input=True)
            self.parent().chat.refresh()
        super().accept()

    def values(self):
        values = {k: get() for k, get in self.fields.items()}
        values["region"] = [] if self.reset.isChecked() else self.parent().opts["region"]
        values["position"] = 69 if self.reset.isChecked() else self.parent().opts["position"]
        return values

    def preview(self):
        self.sample.display(EXAMPLE, self.values())


class Discovery(QThread):
    found = Signal(list)

    def run(self):
        try:
            self.found.emit(sources())
        except Exception:
            self.found.emit([])


class SenseJob(QThread):
    def __init__(self, desk, item, surface, sentence, mode, game, tip):
        super().__init__(desk)
        self.item, self.surface, self.sentence = item, surface, sentence
        self.folder, self.session = desk.folder, desk.session_api
        self.mode, self.game, self.tip = mode, game, tip
        self.result, self.error = None, ""

    def run(self):
        try:
            from sense_router import Context, choose
            ctx = Context(self.item, self.surface, self.sentence)
            self.result = choose(self.folder, ctx, self.mode, game=self.game, session=self.session)
        except ValueError as exc:
            self.error = str(exc)
        except Exception:
            self.error = "选义暂不可用，请检查服务或本地模型"


class Desk(QMainWindow):
    def __init__(self, folder=PROJECT / "data", hotkeys=True, discover=True):
        super().__init__()
        self.setWindowTitle("听页  ·  听写字幕")
        self.setMinimumSize(900, 610)
        area = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1150, area.width()-60), min(780, area.height()-60))
        self.folder = folder
        self.book = Book(folder)
        self.lexicon = Lexicon(ROOT / "ecdict.sqlite")
        self.prefs = folder / "settings.json"
        self.opts = DEFAULT.copy()
        try:
            saved = json.loads(self.prefs.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                self.opts.update({k: v for k, v in saved.items()
                                  if k in DEFAULT and type(v) is type(DEFAULT[k])})
                if type(saved.get("study_size")) is not int:
                    # Preserve the previous appearance until a separate study size is saved.
                    self.opts["study_size"] = min(27, max(17, round(self.opts["size"] * .78)))
                for key in ("size", "study_size"):
                    self.opts[key] = max(FONT_MIN, min(FONT_MAX, self.opts[key]))
        except (OSError, ValueError):
            pass
        self.session_api = None
        self.worker = self.discovery = self.latest = None
        self.pinned = self.closing = False
        self.source_name, self.example_source = "", "示例"
        self.spoken = EXAMPLE
        self.current_clip = self.example_clip = None
        self.player = Player(self)
        self.overlay = Overlay()
        self.overlay.saved.connect(self.save_region)
        self.overlay.studyRequested.connect(self.study)
        self.overlay.picked.connect(self.quick_lookup)
        self.overlay.layer.reader.replay.connect(self.listen)
        self.overlay.layer.reader.pronounce.connect(self.pronounce)
        self.hotkeys = None
        self.make_ui()
        self.show_line(EXAMPLE, "示例", "点击单词或拖选短语")
        self.lookup("lead the way", freeze=False)
        cursor = self.caption.document().find("lead the way")
        self.caption.setTextCursor(cursor)
        self.fill_book()
        self.show_book(False)
        self.populate([])
        if discover:
            self.refresh()
        self.escape = QShortcut(QKeySequence("Esc"), self)
        self.escape.activated.connect(self.release_line)
        if hotkeys:
            self.enable_hotkeys()

    def enable_hotkeys(self):
        if self.hotkeys is None:
            callbacks = {"L": self.study, "H": self.toggle_overlay, "R": self.replay_latest,
                         "B": self.replay_recent}
            self.hotkeys = Hotkeys(callbacks)
            QApplication.instance().installNativeEventFilter(self.hotkeys)
            if self.hotkeys.unavailable:
                self.footer.setText("仅窗口内可用  " + "、".join("Ctrl+Alt+" + k for k in self.hotkeys.unavailable))
                for k in self.hotkeys.unavailable:
                    local = QShortcut(QKeySequence("Ctrl+Alt+" + k), self)
                    local.activated.connect(callbacks[k])

    def make_ui(self):
        base = QWidget()
        self.setCentralWidget(base)
        outer = QVBoxLayout(base)
        outer.setContentsMargins(24, 20, 24, 15)
        outer.setSpacing(16)
        mark = Mark()
        self.setWindowIcon(QIcon(mark.grab()))
        self.state = label("未开始", "flag")
        self.state.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.stop_audio = button("", self.player.stop, "softButton")
        self.stop_audio.hide()
        self.player.status.connect(self.audio_status)
        self.overlay_check = QCheckBox("悬浮字幕")
        self.overlay_check.setChecked(self.opts["overlay"])
        self.overlay_check.toggled.connect(self.set_overlay)
        outer.addLayout(row(mark, label("听页", "brand"), label("听写字幕", "soft"),
                            None, self.stop_audio, self.state, self.overlay_check, button("设置", self.settings), gap=14))
        self.source = QComboBox()
        self.source.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.source.setMaxVisibleItems(14)
        self.source.setMinimumContentsLength(12)
        self.source.activated.connect(self.source_chosen)
        self.reload = button("刷新", self.refresh)
        self.play = button("开始听写", self.toggle, "primary")
        self.play.setMinimumWidth(112)
        self.play.setMinimumHeight(24)
        self.recent = button("回听 15 秒", self.replay_recent, audio=True)
        self.recent.setToolTip("Ctrl + Alt + B　回放最近 15 秒的音频，包含未识别的部分")
        self.recent.setEnabled(False)
        outer.addLayout(row(label("音频来源", "soft"), (self.source, 1), self.reload, self.recent, self.play))
        body = QHBoxLayout()
        body.setSpacing(16)
        outer.addLayout(body, 1)
        left = QVBoxLayout()
        left.setSpacing(14)
        body.addLayout(left, 13)
        stage, box = panel("stage", 21)
        left.addWidget(stage, 4)
        self.tag = label("", "fine")
        self.meter = Meter()
        box.addLayout(row(self.meter, self.tag, None))
        self.caption = Caption()
        self.caption.setStyleSheet("font-size:24px")
        self.caption.held.connect(self.freeze)
        self.caption.picked.connect(lambda text: self.lookup(text, collect=True))
        box.addWidget(self.caption, 1)
        self.lock = button("锁定本句", self.toggle_freeze, "dark")
        self.edit = button("改字", self.correct, "dark")
        self.repeat = button("▶ 朗读", lambda: self.listen(self.spoken, self.current_clip), "dark", audio=True)
        self.speed = choice(["0.75×", "1×", "1.25×"], self.opts["speed"])
        self.speed.setToolTip("回放和朗读速度，变速不变调")
        self.speed.setStyleSheet("QComboBox {color:#dcf4ee; background:#23454b; border:1px solid #386068;"
                                 "min-height:16px; padding:5px 26px 5px 9px; font-size:13px;}")
        self.speed.currentTextChanged.connect(self.set_speed)
        self.try_it = button("试播示例", self.start_sample, "dark")
        box.addLayout(row(self.repeat, self.speed, self.lock, self.edit, None, self.try_it, gap=7))
        history, tabs = panel(margin=15)
        left.addWidget(history, 5)
        self.view_history = button("字幕回看", self.show_history, "tab")
        self.view_dictionary = button("英汉词典", lambda: self.show_book(False), "tab")
        self.view_book = button("生词本", lambda: self.show_book(True), "tab")
        self.views = [self.view_history, self.view_dictionary, self.view_book]
        for view in self.views:
            view.setCheckable(True)
        self.pages = QStackedWidget()
        self.count = label("0 句", "soft")
        self.ago = button("回到最新", self.release_line, "softButton")
        self.ago.setEnabled(False)
        tabs.addLayout(row(*self.views, None, self.count, self.ago, gap=5))
        tabs.addWidget(self.pages, 1)
        transcript = QWidget()
        self.pages.addWidget(transcript)
        box = QVBoxLayout(transcript)
        box.setContentsMargins(0, 0, 0, 0)
        self.lines = QListWidget()
        self.lines.setWordWrap(True)
        self.lines.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lines.setStyleSheet('QListWidget {font: 16px "Segoe UI";}')
        self.lines.itemClicked.connect(self.review)
        self.lines.itemActivated.connect(self.review)
        self.empty = label("开始听写后，最近 100 句定稿会留在这里。\n也可以选择内置示例，试试离线听写。", "soft")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        box.addWidget(self.empty, 1)
        box.addWidget(self.lines, 1)
        self.lines.hide()

        paper = QWidget()
        self.pages.addWidget(paper)
        right = QVBoxLayout(paper)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(7)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(200)
        self.search.setPlaceholderText("输入单词或短语，按回车查词")
        self.search.returnPressed.connect(self.search_word)
        self.search.textChanged.connect(self.filter_book)
        self.center = button("个人词库", self.study_center, "softButton")
        self.center.setToolTip("打开学习中心，查看词条、原声和今日复习")
        right.addLayout(row((self.search, 1), self.center, gap=6))
        self.term = label("", "term")
        self.term.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.term.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.ipa = label("", "ipa")
        self.ipa.setMaximumWidth(135)
        self.sense = QTextEdit(readOnly=True)
        self.dict_data = {}
        self.dict_sources = QComboBox()
        self.dict_sources.currentIndexChanged.connect(self.choose_dictionary)
        self.dict_audio = {accent: button(title, lambda _, a=accent: self.pronounce(self.surface, a),
                                         "softButton", audio=True) for accent, title in (("gb","英音"),("us","美音"))}
        self.sense_jobs, self.sense_queue, self.tip_item = set(), [], None
        self.local_choice = button("语境选义", self.select_sense, "softButton")
        self.local_choice.setToolTip("优先显示已确认和缓存的义项。可在设置中关闭点词自动调用问答 API。")
        self.local_choice.hide()
        self.dict_row = QWidget()
        source_row = row((self.dict_sources, 1), self.local_choice, *self.dict_audio.values(), gap=6)
        source_row.setContentsMargins(0, 0, 0, 0)
        self.dict_row.setLayout(source_row)
        self.detail = label("", "soft")
        self.detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.star = button("加入生词本", self.save_word, "primary")
        self.say_word = button("▶ 发音", lambda: self.pronounce(self.surface), "softButton", audio=True)
        self.word_row = QWidget()
        title_row = row((self.term, 1), self.ipa, self.say_word, self.star, gap=6)
        title_row.setContentsMargins(0, 0, 0, 0)
        self.word_row.setLayout(title_row)
        self.cards = QListWidget()
        self.cards.setWordWrap(True)
        self.cards.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cards.itemClicked.connect(self.open_card)
        self.cards.itemActivated.connect(self.open_card)
        self.book_empty = label("已掌握的词可在个人词库中查看。", "soft")
        self.book_empty.setAlignment(Qt.AlignCenter)
        self.book_empty.setWordWrap(True)
        self.reader_items = [self.word_row, self.dict_row, self.sense, self.detail]
        for w in [*self.reader_items, self.cards, self.book_empty]:
            right.addWidget(w, int(w in (self.sense, self.cards, self.book_empty)))
        self.in_book = False
        self.chat = Tutor(self)
        body.addWidget(self.chat, 10)
        self.footer = label("Ctrl + Alt + L   学习 / 实时      Ctrl + Alt + R   重播上一句      Ctrl + Alt + H   显示 / 隐藏", "soft")
        self.model_label = label("", "soft")
        self.update_model_label()
        outer.addLayout(row(self.footer, None, self.model_label))

    def update_model_label(self):
        self.model_label.setText(f"{self.opts['model']}   ·   {self.opts['device'].upper()}" +
                                 ("   ·   1999" if self.opts["profile"] else ""))

    def persist(self):
        self.prefs.write_text(json.dumps(self.opts, indent=2), encoding="utf-8")

    def audio_status(self, status):
        self.stop_audio.setText(status)
        self.stop_audio.setVisible(bool(status))

    def set_speed(self, value):
        self.opts["speed"] = value
        self.persist()

    def listen(self, text, clip=None, *, word=False):
        self.player.play(text, clip, word=word, speed=float(self.speed.currentText()[:-1]))

    def pronounce(self, word, accent="gb"):
        name = self.lexicon.describe(word)["voices"].get(accent)
        clip = oxford.media(self.lexicon.oxford, name) if name else None
        self.listen(word, clip, word=True)

    def replay_latest(self):
        entry = self.latest_final() if self.lines.count() else self.latest
        if entry:
            if self.overlay.mode == "live" and self.overlay.isVisible():
                self.overlay.pulse.restart()
            self.repeat.pulse.restart()
            self.listen(entry[2], entry[5])

    def replay_recent(self):
        if self.worker and (clip := self.worker.snapshot()):
            self.recent.pulse.restart()
            self.listen("", clip)

    def settings(self, *, api=False):
        if self.overlay.mode == "edit":
            self.overlay.toggle_edit()
        dialog = Settings(self)
        if api:
            dialog.select(2)
        if dialog.exec():
            self.opts.update(dialog.values())
            self.persist()
            self.update_model_label()
            if self.overlay.isVisible():
                self.display_overlay()
        dialog.deleteLater()

    def refresh(self):
        if self.discovery is not None or self.worker:
            return
        self.reload.setEnabled(False)
        self.discovery = Discovery()
        self.discovery.found.connect(self.populate)
        self.discovery.finished.connect(self.discovered)
        self.discovery.start()

    def discovered(self):
        self.discovery.deleteLater()
        self.discovery = None
        self.reload.setEnabled(not self.worker)

    def populate(self, items):
        if self.worker:
            return
        old = self.source.currentData()
        self.source.clear()
        self.source.addItem("选择正在发声的应用或窗口", None)
        for pid, title, active in items:
            self.source.addItem(f"{'正在播放  ·  ' if active else ''}{title[:60]}   ({pid})", pid)
        self.source.addItem("内置示例   ·   无声回放三句英语", -1)
        self.source.addItem("手动输入进程 PID…", -2)
        if old and self.source.findData(old) >= 0:
            self.source.setCurrentIndex(self.source.findData(old))
        elif items and ("1999" in items[0][1] or "重返未来" in items[0][1]):
            self.source.setCurrentIndex(1)

    def source_chosen(self, index):
        if self.source.itemData(index) == -2:
            pid, ok = QInputDialog.getInt(self, "指定进程", "请输入应用进程 PID", 1, 1, 2147483647)
            if not ok:
                self.source.setCurrentIndex(0)
                return
            if self.source.findData(pid) < 0:
                self.source.addItem(f"指定进程  ·  {pid}", pid)
            self.source.setCurrentIndex(self.source.findData(pid))

    def start_sample(self):
        self.source.setCurrentIndex(self.source.findData(-1))
        self.toggle()

    def toggle(self):
        if self.worker:
            self.recent.setEnabled(False)
            self.worker.cancel.set()
            self.play.setEnabled(False)
            self.state.setText("停止中")
            self.overlay.hide()
            return
        pid = self.source.currentData()
        if not pid or pid == -2:
            self.source.showPopup()
            return
        track = None
        if pid == -1:
            track = [ROOT / "samples" / f"{name}.wav" for name in ("lead", "polite", "candle")]
        self.source_name = "示例" if track else ("重返未来：1999" if self.opts["profile"] or
            "1999" in self.source.currentText() else "应用音频")
        self.pinned = False
        self.overlay.hide()
        self.latest = None
        self.try_it.hide()
        self.ago.setEnabled(False)
        self.lines.clear()
        self.show_history()
        self.count.setText("0 句")
        self.lines.hide()
        self.empty.show()
        self.empty.setText("等候第一句语音…")
        self.source.setEnabled(False)
        self.reload.setEnabled(False)
        self.play.setText("停止听写")
        set_role(self.play, "danger")
        self.lock.setText("锁定本句")
        self.state.setText("加载模型中")
        self.show_line("", self.source_name, "等待语音")
        self.display_overlay()
        self.clear_lookup()
        self.worker = Listener(pid, self.opts["model"], self.opts["device"],
                               "1999" if self.opts["profile"] else None, self.opts["preview"], track,
                               review=self.opts["review"], context_review=self.opts["context_review"],
                               music_filter=self.opts["music_filter"])
        self.worker.status.connect(self.state.setText)
        self.worker.level.connect(self.meter.feed)
        self.worker.recent_ready.connect(self.enable_recent)
        self.worker.line.connect(self.receive)
        self.worker.joined.connect(self.receive_joined)
        self.worker.voice.connect(self.overlay.voice_activity, Qt.QueuedConnection)
        self.worker.failure.connect(self.failed)
        self.worker.finished.connect(self.finished)
        self.worker.start()

    def enable_recent(self):
        if self.worker and not self.worker.cancel.is_set():
            self.recent.setEnabled(True)

    def failed(self, message):
        self.empty.setText("听写未能继续，请检查来源或计算设备。")
        if not self.closing:
            QMessageBox.warning(self, "听写中断", "请刷新后重选音频来源。若显存不足，可在设置中改用 CPU。\n\n" + message[:420])

    def finished(self):
        self.recent.setEnabled(False)
        self.worker.deleteLater()
        self.worker = None
        self.source.setEnabled(True)
        self.reload.setEnabled(self.discovery is None)
        self.play.setEnabled(True)
        self.play.setText("开始听写")
        set_role(self.play, "primary")
        self.state.setText("已停止")
        self.meter.bars = [0] * 16
        self.meter.update()
        if not self.lines.count():
            self.empty.setText("未收到有效语音，请确认窗口正在播放语音。")
            self.try_it.show()
        if not self.latest:
            self.overlay.hide()
        if self.closing:
            self.close()

    def latest_final(self):
        if not self.lines.count():
            return None
        item = self.lines.item(0)
        joined = item.data(JOINED)
        return joined[1] if joined else item.data(Qt.UserRole)

    def receive_joined(self, num, count, text, clip):
        # Preserve every original entry and its audio. A study session already
        # on screen keeps its existing snapshot until the next time it opens.
        if (self.worker and self.worker.cancel.is_set()) or not 3 <= count <= self.lines.count():
            return
        items = [self.lines.item(i) for i in range(count)]
        if any(item.data(Qt.UserRole)[0] != num - i or item.data(JOINED)
               for i, item in enumerate(items)):
            return
        first = items[-1].data(Qt.UserRole)
        entry = (num, True, text, first[3] + " · 连听", first[4], clip)
        items[0].setData(JOINED, (count, entry))
        for item in items:
            item.setToolTip("连听版  ·  " + text)
        if self.latest and self.latest[:2] == (num, True):
            self.latest = entry
            if not self.pinned:
                self.present(entry)
            self.display_overlay()

    def receive(self, num, final, text, seconds, clip=None):
        if self.worker and self.worker.cancel.is_set():
            return
        stamp = f"{seconds//60:02d}:{seconds%60:02d}"
        if not text.strip():
            if self.latest and self.latest[0] == num:
                self.latest = self.latest_final()
                if self.latest and not self.pinned:
                    self.present(self.latest)
                elif not self.pinned:
                    self.show_line("", self.source_name, "等待下一句")
                if self.overlay.isVisible():
                    self.display_overlay()
            return
        self.latest = (num, final, text, stamp, self.source_name, clip)
        self.ago.setEnabled(True)
        if final:
            try:
                study_store.observe_line(self.book.db, self.lexicon, self.source_name, text)
            except sqlite3.Error:
                pass  # Busy storage must not interrupt live captions.
            self.empty.hide()
            self.lines.show()
            item = QListWidgetItem(f"{stamp}     {text}")
            item.setData(Qt.UserRole, self.latest)
            self.lines.insertItem(0, item)
            if self.lines.count() > 100:
                self.lines.takeItem(100)
            self.count.setText(f"{self.lines.count()} 句")
            if not self.pinned:
                self.lines.scrollToTop()
            if self.overlay.mode == "study":
                self.overlay.layer.unread += 1
                self.overlay.layer.update()
        if not self.pinned:
            self.present(self.latest)
        self.display_overlay()

    def present(self, entry):
        _, final, text, stamp, source, clip = entry
        self.show_line(text, source, f"{stamp}    {'定稿' if final else '识别中'}", clip)

    def show_line(self, text, source, tag, clip=None):
        self.spoken, self.example_source = text, source
        self.current_clip = clip
        self.repeat.setText("▶ 原声" if clip else "▶ 朗读")
        self.repeat.setToolTip("回放采集的声音" if clip else "没有原声，使用本地英文朗读")
        self.caption.setPlainText(text)
        self.caption.setPlaceholderText("听到英文语音后，字幕会出现在这里。")
        self.tag.setText(tag)
        for control in (self.lock, self.edit, self.repeat):
            control.setEnabled(bool(text))
        self.chat.update_actions()
        self.update_save()

    def clear_lookup(self):
        self.surface = self.word = self.example = self.origin = ""
        self.example_clip = None
        self.say_word.setEnabled(False)
        self.chat.update_actions()
        self.term.setText("")
        self.ipa.clear()
        self.ipa.hide()
        self.dict_data = {}
        self.dict_row.hide()
        self.local_choice.hide()
        self.say_word.show()
        self.detail.setText("查到的单词和对应原句可以一起收藏。")
        self.sense.setPlainText("点击左侧英文中的单词，或拖动选择一段短语。也可以在上方直接输入英文。")
        self.star.setText("加入生词本")
        set_role(self.star, "primary")
        self.star.setEnabled(False)

    def display_overlay(self):
        if not self.opts["overlay"] or self.closing:
            self.overlay.hide()
            return
        text = self.latest[2] if self.latest else ""
        self.overlay.display(text, self.opts, draft=bool(self.latest and not self.latest[1]))

    def save_region(self, screen, rect, sizes):
        self.opts.update(screen=screen, region=rect, **sizes)
        self.persist()

    def quick_lookup(self, text, point, sentence, source, clicked, clip=None):
        if self.overlay.mode != "study":
            return
        surface = clean(text)
        data = self.lexicon.describe(surface)
        self.tip_item = data
        word, ipa, meaning = data["term"], data["phonetic"], data["meaning"]
        if not word:
            return
        title = escape(data["ipaHead"]) + (f"  /{escape(ipa)}/" if ipa else "")
        if clicked or auto_collect(surface, data):
            try:
                added = self.book.save(word, surface, sentence, source, clip, queried=True)
            except sqlite3.Error:
                title += "　保存失败，请检查生词本"
            else:
                if study_store.read_state(self.book.db,word)=="known":
                    title += "　已掌握 · 已记录原句"
                else:
                    title += "　已加入生词本" if added else "　已在生词本"
                if added and self.in_book:
                    self.fill_book(self.search.text())
                self.update_save()
        body = "<br>".join(escape(part) for part in meaning[:220].splitlines()[:5])
        QToolTip.showText(point, f"<b>{title}</b><br>{body or '未找到匹配的释义'}",
                          self.overlay.layer.reader.viewport())
        self.request_sense(data,surface,sentence,"auto",tip=(point,title,body))

    def set_overlay(self, enabled):
        self.opts["overlay"] = enabled
        self.persist()
        if enabled and (self.latest or self.worker):
            self.display_overlay()
        else:
            self.overlay.hide()

    def toggle_overlay(self):
        if self.opts["overlay"] and not self.overlay.isVisible() and (self.latest or self.worker):
            self.display_overlay()
            return
        self.overlay_check.toggle()

    def freeze(self):
        if not self.spoken or self.pinned:
            return
        self.pinned = True
        self.tag.setText("已锁定  ·  可点词或划选")
        self.lock.setText("跟随实时")

    def toggle_freeze(self):
        if self.pinned:
            self.release_line()
        else:
            self.freeze()

    def study(self):
        if QApplication.activeModalWidget():
            return
        if not self.latest and not self.worker and not self.overlay.isVisible():
            return
        if not self.overlay_check.isChecked():
            self.overlay_check.setChecked(True)
        if not self.overlay.isVisible():
            self.display_overlay()
        history = []
        i = 0
        while i < self.lines.count():
            item = self.lines.item(i)
            joined = item.data(JOINED)
            if joined and i + joined[0] <= self.lines.count():
                history.append(joined[1])
                i += joined[0]
            else:
                history.append(item.data(Qt.UserRole))
                i += 1
        history.reverse()
        if self.latest and not self.latest[1]:
            history.append(self.latest)
        reader = self.overlay.layer.reader
        reader.levels = {}
        if self.opts["study_marks"] and self.overlay.mode != "study":
            forms = set(study_store.TOKEN.findall(" ".join(e[2] for e in history).lower().replace("’", "'")))
            levels = study_store.tracked(self.book.db)
            reader.levels = {word: levels.get(term) for word,term in
                             study_store.terms_for(self.lexicon,forms).items()}
        self.overlay.study(history)

    def release_line(self):
        self.pinned = False
        self.lock.setText("锁定本句")
        self.lines.clearSelection()
        self.lines.scrollToTop()
        if self.latest:
            self.present(self.latest)
        else:
            self.show_line(EXAMPLE if not self.worker else "", "示例" if not self.worker else self.source_name,
                           "点击单词或拖选短语" if not self.worker else "等待语音")

    def review(self, item):
        entry = item.data(Qt.UserRole)
        self.present(entry)
        self.freeze()
        self.tag.setText(f"{entry[3]}   ·   回看已锁定")

    def correct(self):
        self.freeze()
        linked = self.example == self.spoken and self.origin == self.example_source
        value, ok = QInputDialog.getMultiLineText(self, "修正转写", "修改当前学习副本，保留原始历史", self.spoken)
        if ok and value.strip():
            self.show_line(" ".join(value.split()), self.example_source, "已修正  ·  学习副本", self.current_clip)
            if linked:
                if self.surface.casefold() in self.spoken.casefold():
                    self.lookup(self.surface)
                else:
                    self.clear_lookup()

    def select_view(self, index):
        self.in_book = index == 2
        self.pages.setCurrentIndex(int(index != 0))
        self.count.setVisible(index == 0)
        self.ago.setVisible(index == 0)
        for i, view in enumerate(self.views):
            view.setChecked(index == i)

    def show_history(self):
        self.select_view(0)

    def show_book(self, yes):
        self.select_view(2 if yes else 1)
        self.search.setPlaceholderText("筛选生词或原句" if yes else "输入单词或短语，按回车查词")
        self.search.clear()
        for w in self.reader_items:
            w.setVisible(not yes)
        self.dict_row.setVisible(not yes and bool(self.dict_data.get("sources")))
        self.ipa.setVisible(not yes and bool(self.ipa.text()))
        if yes:
            self.fill_book()
        else:
            self.cards.hide()
            self.book_empty.hide()

    def study_center(self):
        exe = ROOT / "tingye-reader.exe"
        try:
            subprocess.Popen([str(exe), "--study"], cwd=PROJECT)
        except OSError:
            QMessageBox.information(self, "个人词库", "请用 Reader.cmd 打开阅读器并点击「个人词库」。")

    def filter_book(self, query):
        if self.in_book:
            self.fill_book(query)

    def fill_book(self, query=""):
        self.cards.clear()
        for entry in self.book.entries(query,active_only=True):
            _, term, surface, line, source, _ = entry
            item = QListWidgetItem(f"{surface}     ·    {source}\n{line}" if line else surface)
            item.setData(Qt.UserRole, entry)
            self.cards.addItem(item)
        self.cards.setVisible(bool(self.cards.count()))
        self.book_empty.setVisible(not self.cards.count())
        self.book_empty.setText("没有匹配的生词" if query else "已掌握的词可在个人词库中查看。")

    def open_card(self, item):
        rowid, _, surface, sentence, source, _ = item.data(Qt.UserRole)
        self.show_line(sentence or surface, source, "收藏原句", self.book.audio(rowid))
        self.freeze()
        self.lookup(surface, linked=bool(sentence))
        self.tag.setText("生词本  ·  " + source)

    def search_word(self):
        if not self.in_book and self.search.text().strip():
            self.lookup(self.search.text(), linked=False, collect=True)

    def lookup(self, text, freeze=True, linked=True, *, collect=False):
        surface = clean(text)
        if not surface:
            return
        if freeze and linked:
            self.freeze()
        if self.in_book or self.pages.currentIndex() == 0:
            self.show_book(False)
        self.search.clear()
        self.surface = surface
        self.say_word.setEnabled(True)
        self.say_word.setToolTip("朗读 " + surface)
        self.example_clip = self.current_clip if linked else None
        self.star.setEnabled(True)
        self.dict_data = self.lexicon.describe(surface)
        self.word = self.dict_data["term"]
        phonetic = self.dict_data["phonetic"]
        translation = self.dict_data["meaning"]
        self.example = self.spoken if linked else ""
        self.origin = self.example_source if linked else "手动查词"
        self.chat.update_actions()
        self.term.setText(self.dict_data["ipaHead"] if phonetic and self.dict_data["ipaHead"] != key(surface) else surface)
        self.term.setToolTip(surface)
        self.ipa.setText(f"/{phonetic}/" if phonetic else "")
        self.ipa.setVisible(bool(phonetic))
        if not self.lexicon.db and not self.lexicon.oxford:
            translation = "本地词库尚未安装，请运行 scripts/dictionary_setup.py。"
        self.dict_sources.blockSignals(True)
        self.dict_sources.clear()
        self.dict_sources.addItems([s["label"] for s in self.dict_data["sources"]])
        self.dict_sources.blockSignals(False)
        for accent, btn in self.dict_audio.items():
            btn.setVisible(accent in self.dict_data["voices"])
        self.say_word.setVisible(not self.dict_data["voices"])
        self.dict_row.setVisible(bool(self.dict_data["sources"]))
        self.local_choice.setVisible(bool(self.example) and any(
            src["code"] == "oald9" for src in self.dict_data["sources"]))
        self.local_choice.setText("语境选义")
        self.local_choice.setEnabled(True)
        if self.dict_data["sources"]:
            self.choose_dictionary(0)
        else:
            self.sense.setPlainText(translation or "离线词典中没有完整匹配。可缩小选区、修改拼写，或使用语境讲解。")
        try:
            if collect and auto_collect(surface, self.dict_data):
                self.book.save(self.word, surface, self.example, self.origin, self.example_clip, queried=True)
            self.update_save()
        except sqlite3.Error:
            self.star.setEnabled(False)
            self.star.setText("生词本暂不可用")

        self.request_sense(self.dict_data, surface, self.example, "auto" if collect else "cached",
                           game=not self.origin.startswith("阅读 · "))

    def request_sense(self, item, surface, sentence, mode, *, game=True, tip=None):
        if self.closing or not sentence or not any(s["code"] == "oald9" for s in item["sources"]):
            return
        if mode=="auto" and (not self.opts["auto_sense"] or
                (not self.session_api and not (self.folder/"explanation.dpapi").exists())):
            mode = "cached"
        if mode=="cached" and not (self.folder/"senses.sqlite").exists():
            return
        if tip is None:
            self.local_choice.setDisabled(True)
            self.local_choice.setText("选义中…")
        job = SenseJob(self,item,surface,sentence,mode,game,tip)
        job.finished.connect(self.sense_ready)
        self.sense_queue.append(job)
        self.start_senses()

    def start_senses(self):
        while self.sense_queue and len(self.sense_jobs)<3 and not self.closing:
            job = self.sense_queue.pop(0)
            if job.mode=="auto" and not self.opts["auto_sense"]:
                job.mode = "cached"
            self.sense_jobs.add(job)
            job.start()

    def select_sense(self):
        if not self.example or not self.local_choice.isEnabled():
            return
        item = self.dict_data
        result = item.get("suggestion")
        if not result:
            mode = "interactive" if self.opts["auto_sense"] else "local"
            self.request_sense(item,self.surface,self.example,mode,game=not self.origin.startswith("阅读 · "))
            return
        choices = ["词典未收录或不确定"] + result["options"]
        value, ok = QInputDialog.getItem(self, "核对原句义项", "确认后优先使用你的选择。非空义项和原句会记入笔记。",
                                         choices, result["pick"], False)
        if not ok or self.dict_data is not item:
            return
        pick = choices.index(value)
        from sense_router import Context, confirm
        try:
            ctx = Context(item,self.surface,self.example)
            item["suggestion"] = confirm(self.folder, ctx, result["key"], pick)
            if pick and not (result["model"]=="manual" and result["pick"]==pick):
                study_store.append_note(self.book.db, self.word, result["head"] + " · " + value + "\n" + self.example)
        except (sqlite3.Error, ValueError):
            QMessageBox.warning(self, "无法完整保存", "请检查词库或笔记长度")
        self.choose_dictionary(self.dict_sources.currentIndex())

    def sense_ready(self):
        job = self.sender()
        self.sense_jobs.discard(job)
        job.deleteLater()
        self.start_senses()
        if self.closing:
            return
        result = job.result
        if job.tip is not None:
            point, title, body = job.tip
            if (result and job.item is self.tip_item and self.overlay.mode=="study"
                    and QToolTip.isVisible() and title in QToolTip.text()):
                pick = result["pick"]
                option = result["options"][pick-1] if pick else "暂无匹配"
                suggestion = escape(result["label"]+" · "+option)
                QToolTip.showText(point, f"<b>{title}</b><br><b>{suggestion}</b><br>{body}",
                                  self.overlay.layer.reader.viewport())
            return
        if job.item is not self.dict_data:
            return
        self.local_choice.setEnabled(True)
        self.local_choice.setText("核对义项" if result else "语境选义")
        if job.error:
            if job.mode != "cached":
                self.detail.setText(job.error)
            return
        if result:
            self.dict_data["suggestion"] = result
            index = self.dict_sources.currentIndex()
            if index >= 0 and self.dict_data["sources"][index]["code"] == "oald9":
                self.choose_dictionary(index, keep_position=True)

    def choose_dictionary(self, index, *, keep_position=False):
        if not 0 <= index < len(self.dict_data.get("sources", [])):
            return
        source = self.dict_data["sources"][index]
        if "text" in source:
            self.sense.setPlainText(source["text"])
            return
        scroll = self.sense.verticalScrollBar()
        previous = scroll.value() if keep_position else 0
        matched = False
        parts = []
        result = self.dict_data.get("suggestion")
        if result and source["code"] == "oald9":
            pick = result["pick"]
            choice = result["options"][pick-1] if pick else "暂无匹配，可手动核对"
            title = result["label"] + (" · 缓存" if result["cached"] else "")
            if result.get("fallback"):
                title = "API 暂不可用 · " + title
            parts.append(f'<p style="color:#176152"><b>{title} · {escape(result["head"])} · {escape(choice)}</b></p>')
        for doc in source["articles"]:
            if doc["head"] != key(self.surface) or len(source["articles"]) > 1:
                parts.append(f'<p><b>{escape(doc["head"])}</b></p>')
            for i, s in enumerate(doc["senses"], 1):
                pos = escape(oxford.ABBREV.get(s["pos"], s["pos"]))
                selected = result and source["code"]=="oald9" and result["head"]==doc["head"] and result["pick"]==i
                mark = ""
                if selected:
                    matched = True
                    mark = '<a name="selected-sense"></a>★ '
                parts.append(f'<p><b style="color:#176152">{mark}{i}  {pos}</b>  <b>{escape(s["zh"])}</b>'
                             f'<br>{escape(s["en"])}</p>')
                if s["usage"]:
                    parts.append(f'<i>{escape(s["usage"])}</i>')
                for en, zh in s["examples"]:
                    parts.append(f'<p style="color:#506863;margin-left:12px">· {escape(en)}'
                                 + (f'<br>{escape(zh)}' if zh else '') + '</p>')
        self.sense.setHtml("".join(parts))
        if matched:
            self.sense.scrollToAnchor("selected-sense")
        else:
            scroll.setValue(previous)

    def update_save(self):
        if not getattr(self, "surface", ""):
            return
        active = self.book.in_notebook(self.word)
        known = study_store.read_state(self.book.db,self.word)=="known"
        self.star.setProperty("removeWord",active)
        self.star.setText("移出并标为已掌握" if active else ("已掌握 · 重新加入" if known else "加入生词本"))
        self.star.setToolTip("从生词本移出这个词，保留原句、原声、笔记和听力进度" if active else "将这个词加入生词本")
        set_role(self.star, "softButton" if active else "primary")
        head = f"{self.surface}  →  {self.word}\n" if self.word != key(self.surface) else ""
        excerpt = self.example[:104] + ("…" if len(self.example) > 104 else "")
        if self.dict_data.get("frequency"):
            head += self.dict_data["frequency"] + "\n"
        self.detail.setText(head + (f"{self.origin}  ·  {excerpt}" if excerpt else "手动查词  ·  不附加字幕原句"))
        self.detail.setToolTip(self.example)

    def save_word(self):
        if self.star.property("removeWord"):
            with self.book.db:
                study_store.level(self.book.db,self.word,"read","known")
        else:
            self.book.save(self.word, self.surface, self.example, self.origin, self.example_clip)
        self.update_save()

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type()==QEvent.ActivationChange and self.isActiveWindow()
                and hasattr(self,"in_book") and not self.closing):
            if self.in_book:
                self.fill_book(self.search.text())
            else:
                self.update_save()

    def closeEvent(self, event):
        if not self.closing:
            self.player.close()
        self.closing = True
        self.overlay.close()
        self.sense_queue.clear()
        if self.sense_jobs or self.worker or self.discovery or (self.player.worker and self.player.worker.is_alive()):
            if self.worker:
                self.worker.cancel.set()
            event.ignore()
            QTimer.singleShot(160, self.close)
            return
        if self.hotkeys:
            QApplication.instance().removeNativeEventFilter(self.hotkeys)
            self.hotkeys.close()
        self.book.db.close()
        self.lexicon.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("听页")
    style_app(app)
    window = Desk()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
