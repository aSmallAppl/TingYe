"""In-memory mono audio. No requests, files or GPU allocation during synthesis."""
from fractions import Fraction
from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path
import re
import sys
from typing import NamedTuple, Protocol
import wave

ROOT = Path(__file__).resolve().parents[1] / ".runtime"
sys.path[:0] = [str(ROOT / d) for d in ("speech", "lib")]
RATE = 16000
RECENT_SAMPLES = 15 * RATE
MODEL = ROOT / "models/piper/en_US-lessac-low.onnx"

# comtypes initializes the importing thread and registers main-thread cleanup.
# Import here on the GUI thread, before the audio worker initializes its own COM apartment.
try:
    from comtypes.client import CreateObject
except (ImportError, OSError):
    CreateObject = None


def encode_clip(samples):
    """The exact VAD segment given to the recognizer, encoded as Ogg Opus."""
    import av
    output = BytesIO()
    with av.open(output, "w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=RATE)
        stream.cctx.layout = "mono"
        stream.cctx.bit_rate = 32000
        stream.cctx.options = {"application": "voip", "compression_level": "4"}
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="flt", layout="mono")
        frame.sample_rate = RATE
        for item in (frame, None):
            for packet in stream.encode(item):
                container.mux(packet)
    return output.getvalue()


def decode_clip(clip, container_format="ogg"):
    import av
    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    with av.open(BytesIO(clip), format=container_format) as container:
        data = [out.to_ndarray().tobytes() for frame in container.decode(audio=0)
                for out in resampler.resample(frame)]
        data.extend(out.to_ndarray().tobytes() for out in resampler.resample(None))
    return b"".join(data), RATE


def tempo(pcm, rate, speed):
    if speed == 1:
        return pcm
    import av
    import numpy as np
    frame = av.AudioFrame.from_ndarray(np.frombuffer(pcm, dtype="<i2").reshape(1, -1),
                                       format="s16", layout="mono")
    frame.sample_rate = rate
    frame.time_base = Fraction(1, rate)
    frame.pts = 0
    graph = av.filter.Graph()
    source = graph.add_abuffer(sample_rate=rate, format="s16", layout="mono", time_base=frame.time_base)
    change = graph.add("atempo", str(speed))
    sink = graph.add("abuffersink")
    source.link_to(change)
    change.link_to(sink)
    graph.configure()
    source.push(frame)
    source.push(None)
    data = []
    while True:
        try:
            data.append(sink.pull().to_ndarray().tobytes())
        except (av.error.EOFError, av.error.BlockingIOError):
            break
    return b"".join(data)


def as_wave(pcm, rate, speed=1):
    pcm = tempo(pcm, rate, speed)
    if not pcm:
        raise ValueError("没有可播放的声音")
    data = BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes(pcm)
    return data.getvalue(), round(len(pcm) * 500 / rate)


class Voice(Protocol):
    """A replaceable speech backend: signed 16-bit mono PCM and its sample rate."""
    def synthesize(self, text: str) -> tuple[bytes, int]: ...


class SystemVoice:
    def synthesize(self, text):
        import winreg
        if CreateObject is None:
            raise RuntimeError("Windows 语音组件不可用")
        voice = CreateObject("SAPI.SpVoice", dynamic=True)
        # GetVoices can fail on multilingual systems with a broken unrelated token.
        base = r"SOFTWARE\Microsoft\Speech\Voices\Tokens"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as key:
            names = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
        for name in sorted(names, key=lambda n: "ZIRA" not in n.upper()):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base + "\\" + name + "\\Attributes") as key:
                    if "409" not in winreg.QueryValueEx(key, "Language")[0].split(";"):
                        continue
                token = CreateObject("SAPI.SpObjectToken", dynamic=True)
                token.SetId("HKEY_LOCAL_MACHINE\\" + base + "\\" + name)
                voice.Voice = token
                break
            except OSError:
                continue
        else:
            raise RuntimeError("请在 Windows 中安装美式英语语音")
        stream = CreateObject("SAPI.SpMemoryStream", dynamic=True)
        fmt = CreateObject("SAPI.SpAudioFormat", dynamic=True)
        fmt.Type = 22  # SAFT22kHz16BitMono
        stream.Format = fmt
        voice.AudioOutputStream = stream
        voice.Speak(text, 16)  # SVSFIsNotXML, even for pasted text
        return bytes(stream.GetData()), 22050


class PiperVoice:
    engine = None

    def synthesize(self, text):
        if self.engine is None:
            import onnxruntime as ort
            from piper_tts import PiperConfig, PiperVoice as Engine
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            config = json.loads(MODEL.with_suffix(".onnx.json").read_text(encoding="utf-8"))
            session = ort.InferenceSession(str(MODEL), sess_options=options, providers=["CPUExecutionProvider"])
            self.engine = Engine(session=session, config=PiperConfig.from_dict(config))
        chunks = list(self.engine.synthesize(text))
        if not chunks:
            raise ValueError("没有英文")
        pause = bytes(round(chunks[0].sample_rate * .16) * 2)
        return pause.join(c.audio_int16_bytes for c in chunks), chunks[0].sample_rate


class UncutAudio(NamedTuple):
    """Snapshot of recent input frames, independent of VAD and Opus clips."""
    frames: tuple

    def pcm(self):
        import numpy as np
        samples = np.concatenate(self.frames)[-RECENT_SAMPLES:]
        return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()


class Speech:
    def __init__(self, words: Voice | None = None, examples: Voice | None = None):
        self.words = words or SystemVoice()
        self.examples = examples or PiperVoice()
        self.word = lru_cache(maxsize=64)(self.synthesize_word)

    def synthesize_word(self, text):
        try:
            return self.words.synthesize(text)
        except Exception:
            return self.examples.synthesize(text)

    def render(self, text, clip, word, speed):
        if isinstance(clip, UncutAudio):
            return as_wave(clip.pcm(), RATE, speed), "连续原声"
        if clip and word:
            try:
                return as_wave(*decode_clip(clip, "mp3"), speed), "词典发音"
            except (ValueError, OSError):
                return as_wave(*self.word(text[:200]), speed), "单词发音"
        if clip:
            return as_wave(*decode_clip(clip), speed), "原声"
        if not text.strip():
            raise ValueError("没有可朗读的文字")
        if word:
            return as_wave(*self.word(text[:200]), speed), "单词发音"
        try:
            audio = self.examples.synthesize(text[:600])
        except Exception:
            return as_wave(*self.words.synthesize(text[:600]), speed), "系统朗读"
        return as_wave(*audio, speed), "例句朗读"


def english_parts(text):
    """Take English runs from a bilingual answer; never send them anywhere."""
    groups = re.findall(r"[A-Za-z][A-Za-z0-9’'.,:;!? \t…\-]*", text)
    phrases = [" ".join(item.split()).strip(" .,:;-") for item in groups]
    phrases = list(dict.fromkeys(p for p in phrases if p))
    sentences = [p for p in phrases if len(p.split()) >= 2]
    return ". ".join(sentences or phrases)[:600]
