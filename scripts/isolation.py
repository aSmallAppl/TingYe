"""Check WASAPI process isolation with two quiet, simultaneous test tones."""
from contextlib import ExitStack
import io
import math
import struct
import subprocess
import sys
from time import perf_counter
import wave


def tone(hz):
    import winsound
    data = io.BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(b"".join(struct.pack("<h", round(12 * math.sin(2 * math.pi * hz * i / 16000)))
                                 for i in range(16000)))
    print("ready", flush=True)
    input()
    winsound.PlaySound(data.getvalue(), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
    sys.stdin.readline()


def test():
    from engine import np
    import capture_system_or_process_audio as cap

    freqs = (440, 880)
    with ExitStack() as stack:
        children, streams = [], []
        for hz in freqs:
            child = subprocess.Popen([sys.executable, "-B", __file__, str(hz)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True)
            stack.callback(child.wait, timeout=5)
            stack.callback(child.stdin.close)
            if child.stdout.readline().strip() != "ready":
                raise RuntimeError("Test player failed")
            children.append(child)
            fmt = cap.OutputConverter(rate=16000, channels=1, sample_format="f32")
            stream = cap.capture(cap.process(child.pid, scope="tree"), output_converter=fmt, silence_on_idle=True)
            streams.append(stack.enter_context(stream))
        for child in children:
            print("play", file=child.stdin, flush=True)
        buffers = [bytearray(), bytearray()]
        end = perf_counter() + 1.8
        while perf_counter() < end:
            for stream, buf in zip(streams, buffers):
                for block in stream.read(frames=1600, timeout_ms=10).blocks:
                    buf.extend(block.to_bytes())
    for i, buf in enumerate(buffers):
        x = np.frombuffer(buf, dtype="<f4")
        if x.size < 8000:
            raise RuntimeError(f"Insufficient test samples: {[len(x)//4 for x in buffers]}")
        spectrum = abs(np.fft.rfft(x))
        axis = np.fft.rfftfreq(len(x), 1 / 16000)
        peaks = [float(spectrum[abs(axis - hz) < 5].max()) for hz in freqs]
        ratio = 20 * math.log10((peaks[i] + 1e-12) / (peaks[1 - i] + 1e-12))
        print(f"Target {freqs[i]} Hz: {ratio:.1f} dB above other process at {freqs[1-i]} Hz")
        if ratio < 25 or peaks[i] / len(x) < 1e-6:
            raise RuntimeError("Process isolation could not be confirmed")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        tone(int(sys.argv[1]))
    else:
        test()
