"""Local game session for the Tauri window. Qt owns capture, hotkeys and overlay."""
import json
import os
from pathlib import Path
import sys
from threading import Thread, Timer

sys.path.insert(0, str(Path(__file__).resolve().parent))
from desktop import QApplication, Desk, Qt, Settings, style_app, study_store, clean, auto_collect
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QCursor
from tutor import chat_service
import task_models
from learning import explain


class Session(Desk):
    def __init__(self, **kwargs):
        self.problem = ""
        self.settings_window = None
        self.revision = 0
        self.run_id = 0
        self.game_open = False
        self.replies = {}
        super().__init__(**kwargs)
        self.chat_menu = task_models.chat_options(self.folder).get("text")

    def failed(self, message):
        self.problem = "听写中断，请检查音频来源和识别设备。" + message[:300]

    def closeEvent(self, event):
        super().closeEvent(event)
        if event.isAccepted():
            QApplication.instance().quit()

    def show_line(self, *args, **kwargs):
        super().show_line(*args, **kwargs)
        self.revision += 1

    def open_settings(self, tab):
        window = self.settings_window
        if window is None:
            if self.overlay.mode == "edit":
                self.overlay.toggle_edit()
            window = self.settings_window = Settings(self)
            window.finished.connect(self.finish_settings)

            def clear_reference():
                # A quick reopen can precede the old dialog's deferred deletion.
                if self.settings_window is window:
                    self.settings_window = None
            window.destroyed.connect(clear_reference)

        window.select(tab)
        if window.isMinimized():
            window.showNormal()
        elif not window.isVisible():
            window.open()
        # The Qt parent is hidden. Use the display of the settings button.
        screen = QApplication.screenAt(QCursor.pos())
        if screen and not screen.availableGeometry().contains(window.frameGeometry().center()):
            frame = window.frameGeometry()
            frame.moveCenter(screen.availableGeometry().center())
            window.move(frame.topLeft())
        window.raise_()
        window.activateWindow()

    def finish_settings(self, ok):
        window = self.sender()
        if window is not self.settings_window:
            return
        self.settings_window = None
        try:
            if ok:
                self.chat_menu = (task_models.options(self.session_api, {}, "text") if self.session_api
                                  else task_models.chat_options(self.folder).get("text"))
                self.opts.update(window.values())
                self.persist()
                self.update_model_label()
                if self.overlay.isVisible():
                    self.display_overlay()
        finally:
            window.deleteLater()

    def capture(self, pid):
        if self.worker or self.discovery:
            raise ValueError("请等当前操作完成")
        if type(pid) is not int or not (pid == -1 or 0 < pid <= 2147483647):
            raise ValueError("请选择声音来源或输入进程 PID")
        if self.source.findData(pid) < 0:
            self.source.addItem("指定进程 · "+str(pid), pid)
        self.source.setCurrentIndex(self.source.findData(pid))
        self.problem = ""
        self.run_id += 1
        self.toggle()

    def lookup_from_page(self, req):
        linked = req.get("linked", True)
        surface = clean(req["word"])[:120]
        if not surface:
            raise ValueError("请选择单词")
        item = self.lexicon.describe(surface)
        if not auto_collect(surface, item):
            raise ValueError("未找到这个短语，请缩小选区")
        if linked:
            self.freeze()
        term = item["term"]
        self.book.save(term, surface, self.spoken if linked else "",
                       self.example_source if linked else "手动查词",
                       self.current_clip if linked else None, queried=True)
        return dict(item, surface=surface, sentence=self.spoken if linked else "",
                    readState=study_store.read_state(self.book.db, term))

    def ask(self, req):
        config = chat_service(self, req.get("chatModel", ""))
        if not config:
            raise ValueError("请先在「设置 → 分任务模型」配置 API")
        if self.replies:
            raise ValueError("上一条提问仍在处理中")
        question, quote = req["question"].strip()[:600], req["quote"][:120]
        sentence = self.spoken
        history = [(q[:600], term[:120], a[:3000]) for q, term, a in req.get("history", [])[-2:]]
        self.replies["answer"] = None

        def answer():
            try:
                self.replies["answer"] = {"text": explain(*config, sentence, quote, question, history)}
            except Exception:
                self.replies["answer"] = {"error": "讲解失败，请检查网络或问答 API 设置"}
        Thread(target=answer, daemon=True).start()

    def status_data(self, req):
        latest = self.lines.item(0).data(Qt.UserRole)[0] if self.lines.count() else None
        signature = [self.run_id, latest]
        data = dict(status=self.state.text(), running=bool(self.worker), locked=self.pinned,
                    stopping=bool(self.worker and self.worker.cancel.is_set()), error=self.problem,
                    text=self.spoken, tag=self.tag.text(), source=self.example_source,
                    clip=bool(self.current_clip), recent=self.recent.isEnabled(), revision=self.revision,
                    overlay=self.opts["overlay"], mode=self.overlay.mode, settings=bool(self.settings_window),
                    model=self.opts["model"], device=self.opts["device"], speed=self.opts["speed"],
                    auto=self.opts["auto_sense"] and self.session_api is None, signature=signature, level=self.meter.bars,
                    sound=self.stop_audio.text(), discovering=bool(self.discovery),
                    selected=self.source.currentData(), blocked=self.hotkeys.unavailable if self.hotkeys else [],
                    chatMenu=self.chat_menu, api=bool(self.session_api or (self.folder / "explanation.dpapi").is_file()))
        if signature != req.get("signature"):
            data["lines"] = []
            for i in range(self.lines.count()):
                n, _, text, stamp, _, clip = self.lines.item(i).data(Qt.UserRole)
                data["lines"].append(dict(id=n, text=text, stamp=stamp, clip=bool(clip)))
        if req["op"] in ("connect", "sources", "archive") or req.get("sources"):
            data["sources"] = [[self.source.itemData(i),self.source.itemText(i)]
                               for i in range(self.source.count())]
        return data

    def dispatch(self, req):
        op = req["op"]
        if op in ("lookup", "pin", "play", "correct", "ask") and req.get("revision") != self.revision:
            raise ValueError("字幕刚刚更新，请重新选择")
        if op in ("connect", "archive") and not self.game_open:
            self.enable_hotkeys()
            self.refresh()
            self.game_open = True
        if op == "archive":
            row = self.book.db.execute("SELECT sentence,source FROM entries WHERE id=?",
                                       (req["id"],)).fetchone()
            if not row or not row[0]:
                raise ValueError("找不到收藏的原句")
            clip = self.book.audio(req["id"])
            if not (self.pinned and (self.spoken,self.example_source,self.current_clip) == (*row,clip)):
                self.show_line(row[0],row[1],"词库原句",clip)
            self.freeze()
            self.tag.setText("词库原句 · 已锁定")
        elif op == "start":
            self.capture(req["pid"])
        elif op == "stop":
            if self.worker:
                self.toggle()
        elif op == "sources":
            self.refresh()
        elif op == "overlay":
            self.overlay_check.setChecked(bool(req["value"]))
        elif op == "study":
            self.study()
        elif op == "play":
            self.listen(self.spoken, self.current_clip)
        elif op == "silence":
            self.player.stop()
        elif op == "speed" and req.get("value") in ("0.75×", "1×", "1.25×"):
            self.speed.setCurrentText(req["value"])
        elif op == "latest":
            self.replay_latest()
        elif op == "recent":
            self.replay_recent()
        elif op == "pin":
            self.toggle_freeze()
        elif op == "correct":
            text = " ".join(req["text"].split())[:1600]
            if text:
                self.freeze()
                self.show_line(text, self.example_source, "已修正 · 学习副本", self.current_clip)
        elif op == "select":
            item = next((self.lines.item(i) for i in range(self.lines.count())
                         if self.lines.item(i).data(Qt.UserRole)[0] == req["id"]), None)
            if item is None or req.get("run") != self.run_id:
                raise ValueError("这句字幕已经不在当前记录中")
            self.review(item)
        elif op == "settings":
            self.open_settings({"voice":1, "api":2, "vision":2, "models":2}.get(req.get("tab"), 0))
        elif op == "lookup":
            return self.lookup_from_page(req)
        elif op == "ask":
            self.freeze()
            self.ask(req)
        elif op == "answer":
            return self.replies.pop("answer") if self.replies.get("answer") else None
        elif op not in ("connect", "poll"):
            raise ValueError("未知操作")
        return self.status_data(req)


class Channel(QObject):
    received = Signal(object)
    disconnected = Signal()


def main():
    # Native libraries and the model loader may print diagnostics. Reserve a separate
    # descriptor for the line-delimited protocol before loading the capture engine.
    output = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("听页")
    style_app(app)
    session = Session(hotkeys=False, discover=False)
    channel = Channel()

    def process(request):
        try:
            reply = {"value": session.dispatch(request)}
        except ValueError as error:
            reply = {"error": str(error)}
        except Exception:
            reply = {"error": "听写字幕操作失败，请检查输入与本地组件"}
        try:
            output.write(json.dumps(reply, ensure_ascii=False).encode("utf8")+b"\n")
            output.flush()
        except OSError:
            session.close()

    def listen():
        try:
            for line in sys.stdin.buffer:
                channel.received.emit(json.loads(line))
        finally:
            # The host has closed or crashed. Cancel capture even if a native dialog is open.
            timeout = Timer(12, lambda: os._exit(0))
            timeout.daemon = True
            timeout.start()
            channel.disconnected.emit()

    channel.received.connect(process, Qt.QueuedConnection)
    channel.disconnected.connect(session.close, Qt.QueuedConnection)
    Thread(target=listen, daemon=True).start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
