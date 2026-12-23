"""Windows window picker, global shortcuts and the audio worker for the Qt client."""
import ctypes as ct
from ctypes import wintypes as win
from collections import deque
import os
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from time import monotonic

from PySide6.QtCore import QAbstractNativeEventFilter, QThread, Signal


def sources():
    seen = {}
    try:
        import capture_system_or_process_audio as cap
        catalog = cap.discover(active_only=False, include_inputs=False)
        for target in [*catalog.processes, *catalog.applications]:
            if target.pid and target.pid != os.getpid():
                previous = seen.get(target.pid)
                seen[target.pid] = (target.name or str(target.pid),
                                    bool(target.active_audio or (previous and previous[1])))
    except Exception:
        pass  # Window enumeration also works for games with no open audio session yet.
    user = ct.windll.user32

    @ct.WINFUNCTYPE(win.BOOL, win.HWND, win.LPARAM)
    def visit(hwnd, _):
        hwnd = win.HWND(hwnd)
        if not user.IsWindowVisible(hwnd):
            return True
        pid = win.DWORD()
        user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        if not pid.value or pid.value == os.getpid():
            return True
        title = ct.create_unicode_buffer(256)
        user.GetWindowTextW(hwnd, title, len(title))
        if title.value.strip() and title.value != "Program Manager":
            seen[pid.value] = (title.value.strip(), seen.get(pid.value, ("", False))[1])
        return True

    user.EnumWindows(visit, 0)
    def priority(item):
        _, (name, active) = item
        game = any(s in name.lower() for s in ("1999", "重返未来", "reverse:"))
        return not game, not active, name.casefold()
    return [(pid, title, active) for pid, (title, active) in sorted(seen.items(), key=priority)]


class Hotkeys(QAbstractNativeEventFilter):
    def __init__(self, callbacks):
        super().__init__()
        self.registered = {}
        self.unavailable = []
        for i, (key, action) in enumerate(callbacks.items(), 341):
            # MOD_NOREPEAT | MOD_ALT | MOD_CONTROL
            if ct.windll.user32.RegisterHotKey(None, i, 0x4003, ord(key)):
                self.registered[i] = action
            else:
                self.unavailable.append(key)

    def nativeEventFilter(self, kind, message):
        if bytes(kind).startswith(b"windows"):
            msg = win.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam in self.registered:
                self.registered[msg.wParam]()
                return True, 0
        return False, 0

    def close(self):
        for code in self.registered:
            ct.windll.user32.UnregisterHotKey(None, code)
        self.registered.clear()


class Listener(QThread):
    line = Signal(int, bool, str, int, object)
    joined = Signal(int, int, str, object)
    voice = Signal()
    recent_ready = Signal()
    status = Signal(str)
    failure = Signal(str)
    level = Signal(float)

    def __init__(self, pid, model, device, profile, preview, track=None, *, review=True,
                 context_review=False, music_filter=True):
        super().__init__()
        self.pid, self.model, self.device = pid, model, device
        self.profile, self.preview, self.track = profile, preview, track
        self.review = review
        self.context_review = context_review
        self.music_filter = music_filter
        self.cancel = Event()
        self.recent = None
        self.recent_lock = Lock()

    def snapshot(self):
        from speech import UncutAudio
        with self.recent_lock:
            if self.recent and not self.cancel.is_set():
                return UncutAudio(tuple(self.recent))
        return None

    def run(self):
        try:
            self.listen()
        except Exception as exc:
            if not self.cancel.is_set():
                self.failure.emit(f"{type(exc).__name__}  {exc}")
        finally:
            with self.recent_lock:
                self.recent = None

    def listen(self):
        from engine import RATE, ContextReview, audio, caption, game_hints, load, np, recognize
        from live import FRAME, Detector, chunks, replay, segment
        from speech import RECENT_SAMPLES, encode_clip
        jobs, done, errors = Queue(4), Event(), []
        context = ContextReview() if self.context_review else None
        hints = game_hints(self.profile)
        detector = Detector()
        model = load(self.model, self.device)
        if self.cancel.is_set():
            return
        recognize(model, np.zeros(RATE, dtype=np.float32))

        def frames():
            if self.track:
                samples = [audio(p) for p in self.track]
                self.status.emit("正在回放")
                yield from replay(np.concatenate([np.pad(x, (0, RATE // 2)) for x in samples]))
                return
            import capture_system_or_process_audio as cap
            converter = cap.OutputConverter(rate=RATE, channels=1, sample_format="f32")
            target = cap.process(self.pid, scope="tree")
            with cap.capture(target, output_converter=converter, silence_on_idle=True) as stream:
                self.status.emit("正在聆听")
                yield from chunks(stream, float("inf"), self.cancel)

        def metered():
            recent = deque(maxlen=(RECENT_SAMPLES + FRAME - 1) // FRAME)
            with self.recent_lock:
                self.recent = recent
            last = monotonic()
            heard, waiting = last, False
            peak = 0
            for frame in frames():
                if self.cancel.is_set():
                    break
                with self.recent_lock:
                    recent.append(frame)
                if len(recent) == 1:
                    self.recent_ready.emit()
                peak = max(peak, float(np.abs(frame).max()))
                if monotonic() - last >= .1:
                    if peak > .0001:
                        heard = monotonic()
                        if waiting:
                            self.status.emit("正在聆听")
                            waiting = False
                    elif not self.track and not waiting and monotonic() - heard > 15:
                        self.status.emit("未检测到声音，请检查来源")
                        waiting = True
                    self.level.emit(peak)
                    peak, last = 0, monotonic()
                yield frame

        sample_start = 0

        def mark_start(offset):
            nonlocal sample_start
            sample_start = offset

        def submit(num, final, parts, voiced):
            if self.cancel.is_set() or (not final and not jobs.empty()):
                return
            try:
                jobs.put_nowait((num, final, np.concatenate(parts), int(monotonic() - start),
                                 sample_start, voiced))
            except Full:
                self.status.emit("处理积压，部分台词已跳过")

        def produce():
            try:
                segment(metered(), detector, submit, self.preview, on_voice=self.voice.emit,
                        on_start=mark_start if context else None, with_evidence=True)
            except Exception as exc:
                errors.append(exc)
            finally:
                done.set()

        if self.cancel.is_set():
            return
        start = monotonic()
        producer = Thread(target=produce, daemon=True)
        producer.start()
        audio_ok = True
        try:
            while not self.cancel.is_set() and (not done.is_set() or not jobs.empty()):
                try:
                    num, final, data, timestamp, offset, voiced = jobs.get(timeout=.1)
                except Empty:
                    continue
                if not final and not jobs.empty():
                    continue
                result, _ = caption(model, data, hints=hints, final=final, review=self.review,
                                    voiced_frames=voiced, music_filter=self.music_filter,
                                    busy=lambda: self.cancel.is_set() or not jobs.empty())
                if not self.cancel.is_set() and (result or final):
                    clip = None
                    if result and audio_ok:
                        try:
                            clip = encode_clip(data)
                        except Exception:
                            audio_ok = False
                            self.status.emit("原声压缩失败，继续听写")
                    self.line.emit(num, final, result, timestamp, clip)
                    if final and context and audio_ok:
                        try:
                            revision = context.add(model, offset, data, result, hints=hints,
                                                   busy=lambda: self.cancel.is_set() or not jobs.empty())
                            if revision and not self.cancel.is_set():
                                count, text, pcm = revision
                                self.joined.emit(num, count, text, encode_clip(pcm))
                        except (RuntimeError, MemoryError, ValueError, OSError):
                            context = None
                            self.status.emit("连听复核不可用，继续逐句听写")
        finally:
            if not done.is_set():
                self.cancel.set()
            producer.join(timeout=3)
        if errors:
            raise errors[0]
