"""One cancellable local playback channel, with synthesis off the Qt thread."""
import ctypes as ct
from queue import Queue
from threading import Thread

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from speech import Speech


class Player(QObject):
    status = Signal(str)
    rendered = Signal(int, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.jobs = Queue()
        self.worker = None
        self.serial = 0
        self.buffer = None
        self.engine = Speech()
        self.rendered.connect(self.ready, Qt.QueuedConnection)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.stop)
        self.output = ct.WinDLL("winmm").PlaySoundW
        self.output.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_uint]
        self.output.restype = ct.c_int

    def play(self, text, clip=None, *, word=False, speed=1.0):
        if not text and not clip:
            return
        self.stop()
        self.status.emit("准备声音…")
        if self.worker is None:
            self.worker = Thread(target=self.run, daemon=True)
            self.worker.start()
        self.jobs.put((self.serial, text, clip, word, speed))

    def run(self):
        ole = ct.WinDLL("ole32")
        initialized = ole.CoInitialize(None) >= 0
        try:
            while (job := self.jobs.get()) is not None:
                number, *args = job
                if number != self.serial:
                    continue
                try:
                    result = self.engine.render(*args)
                except Exception:
                    result = None
                try:
                    self.rendered.emit(number, result)
                except RuntimeError:
                    break
        finally:
            if initialized:
                ole.CoUninitialize()

    def ready(self, number, result):
        if number != self.serial:
            return
        if result:
            (data, ms), name = result
            # PlaySoundW(SND_MEMORY | SND_ASYNC | SND_NODEFAULT) borrows this buffer.
            self.buffer = ct.create_string_buffer(data)
            if self.output(self.buffer, None, 0x0007):
                self.status.emit("停止 · " + name)
                self.timer.start(ms + 180)
                return
            self.buffer = None
        self.status.emit("播放失败")
        self.timer.start(2500)

    def stop(self):
        self.serial += 1
        self.timer.stop()
        if self.buffer is not None:
            self.output(None, None, 0)
            self.buffer = None
        self.status.emit("")

    def close(self):
        self.stop()
        if self.worker is not None:
            self.jobs.put(None)
