"""Console feasibility test. Only capture an explicitly supplied PID or this process."""
import argparse
from collections import deque
import io
import os
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import perf_counter, sleep
import wave

from engine import RATE, ROOT, audio, caption, game_hints, load, np, recognize
from faster_whisper.vad import get_vad_model

FRAME = 512  # 32 ms Silero input at 16 kHz
LOOKBACK = 3 * RATE
PADDING = 8  # 256 ms of breathing room around speech
ANCHOR = 16  # 512 ms of clear speech before a possible break
NOISY_GAP = 20  # 640 ms, allowing a brief rise in VAD from effects


class _VadState:
    def __init__(self):
        self.session = get_vad_model().session
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros_like(self.h)
        self.context = np.zeros(64, dtype=np.float32)

    def probability(self, frame):
        joined = np.concatenate((self.context, frame))[None, :]
        output, self.h, self.c = self.session.run(
            None, {"input": joined, "h": self.h, "c": self.c})
        self.context = frame[-64:]
        return float(output.item())


class Detector:
    """Limit Silero's history without cold starts at window boundaries."""
    WINDOW = 4 * RATE // FRAME
    PEAK_LIMIT = .35

    def __init__(self):
        self.active = _VadState()
        self.warming = None
        self.count = 0
        self.peaks = deque(maxlen=(2 * RATE + FRAME - 1) // FRAME)

    def probability(self, frame):
        # Loud game effects can suppress subsequent speech scores. Attenuate
        # only the VAD input, never the samples kept for Whisper or playback.
        self.peaks.append(float(np.abs(frame).max()))
        peak = max(self.peaks)
        if peak > self.PEAK_LIMIT:
            frame = frame * (self.PEAK_LIMIT / peak)

        # Run a fresh state alongside the old one for four seconds. Swap
        # states without cutting the current line or replaying any frames.
        if self.count == self.WINDOW:
            if self.warming is not None:
                self.active = self.warming
            self.warming = _VadState()
            self.count = 0
        self.count += 1
        if self.warming is not None:
            self.warming.probability(frame)
        return self.active.probability(frame)


def chunks(stream, deadline, stop):
    pending = bytearray()
    while not stop.is_set() and perf_counter() < deadline:
        result = stream.read(frames=FRAME, timeout_ms=100)
        for block in result.blocks:
            pending.extend(block.to_bytes())
        while len(pending) >= FRAME * 4:
            yield np.frombuffer(bytes(pending[:FRAME * 4]), dtype="<f4")
            del pending[:FRAME * 4]


def replay(samples):
    start = perf_counter()
    for i in range(0, len(samples), FRAME):
        sleep(max(0, start + (i + FRAME) / RATE - perf_counter()))
        frame = samples[i:i + FRAME]
        yield np.pad(frame, (0, FRAME - len(frame)))


def play_test():
    import winsound
    data = io.BytesIO()
    with wave.open(data, "wb") as f:
        f.setparams((1, 2, RATE, 0, "NONE", ""))
        f.writeframes((audio(ROOT / "samples/polite.wav") * 0.08 * 32767).astype("<i2").tobytes())
    winsound.PlaySound(data.getvalue(), winsound.SND_MEMORY | winsound.SND_NODEFAULT)


def source(args, stop):
    if args.suite:
        yield from replay(args.track)
        return
    if args.file:
        yield from replay(np.pad(audio(args.file), (0, RATE)))
        return
    import capture_system_or_process_audio as cap
    pid = os.getpid() if args.self_test else args.pid
    converter = cap.OutputConverter(rate=RATE, channels=1, sample_format="f32")
    with cap.capture(cap.process(pid, scope="tree"), output_converter=converter,
                     silence_on_idle=True) as stream:
        print(f"PID {pid} | 16 kHz mono | Ctrl+C to stop", flush=True)
        if args.self_test:
            Thread(target=play_test, daemon=True).start()
        duration = 6 if args.self_test else args.seconds
        deadline = perf_counter() + duration if duration else float("inf")
        yield from chunks(stream, deadline, stop)


def speech_prefix(before):
    """Keep faint audio, but skip long stretches of silence before it."""
    frames = list(before)
    before.clear()
    first = next((i for i, frame in enumerate(frames)
                  if np.abs(frame).max() > .0001), len(frames))
    frames = frames[max(0, first - PADDING):]
    excess = len(frames) * FRAME - LOOKBACK
    if excess > 0:
        frames[0] = frames[0][excess:]
    return frames


def noisy_pause(levels):
    """A sustained drop after clear speech, interrupted by a weak sound."""
    if len(levels) < ANCHOR + NOISY_GAP:
        return False
    history = list(levels)
    gap = history[ANCHOR:]
    return (sum(p >= .75 for p in history[:ANCHOR]) >= 10
            and max(gap) < .70
            and sum(p >= .50 for p in gap) <= 6
            and sum(gap) < .38 * NOISY_GAP
            and sum(gap[:5]) < .35 * 5)


def segment(frames, detector, submit, preview, on_voice=None, *, on_start=None,
            with_evidence=False):
    before = deque(maxlen=(LOOKBACK + FRAME - 1) // FRAME)
    recent = deque(maxlen=6)
    levels = deque(maxlen=ANCHOR + NOISY_GAP)
    follow_until = -1
    speech = []
    silent = number = 0
    peak = 0.0

    def emit(final):
        if with_evidence:
            submit(number, final, speech, voiced)
        else:
            submit(number, final, speech)

    for index, frame in enumerate(frames):
        peak = max(peak, float(np.abs(frame).max()))
        probability = detector.probability(frame)
        if probability >= .5:
            follow_until = index + LOOKBACK // FRAME
        if not speech:
            # A quiet follow-up under music may never reach the normal onset
            # threshold. Require sustained evidence near a confident line.
            recent.append(probability)
            quiet = probability < .5
            if quiet and not (index <= follow_until and max(recent) >= .30
                              and sum(p >= .18 for p in recent) >= 4):
                before.append(frame)
                continue
            recent.clear()
            levels.clear()
            number += 1
            speech = speech_prefix(before)
            prefix = len(speech)
            voiced = 0
            if on_start is not None:
                # The oldest prefix frame may have been trimmed to LOOKBACK.
                on_start(index * FRAME - sum(map(len, speech)))
            silent = 0
            next_preview = 25
        speech.append(frame)
        levels.append(probability)
        if probability >= .5:
            quiet = False
            voiced += 1
        silent = silent + 1 if probability < (.15 if quiet else .35) else 0
        if not silent and on_voice is not None:
            on_voice()
        # Allow an extra 288 ms after very short fragments such as "Lead ...".
        elapsed = len(speech) - prefix
        spoken_frames = elapsed - silent
        hangover = 25 if quiet or spoken_frames <= 14 else 16
        pause = silent if silent >= hangover else 0
        # Only relax the continuous-silence rule on established lines.
        # Require a quiet tail so the next onset cannot trigger a cut.
        if (not pause and not quiet and (elapsed - NOISY_GAP) * FRAME >= 2 * RATE
                and silent >= 5 and noisy_pause(levels)):
            pause = NOISY_GAP
        if pause or elapsed >= 375:
            if pause:
                # Keep the word ending, then carry the remaining samples
                # forward exactly once, including any quiet onset.
                cut = len(speech) - pause + PADDING
                if with_evidence:
                    # An interrupted pause can contain a few high VAD scores
                    # in the part carried forward to the next utterance.
                    voiced -= sum(p >= .5 for p in list(levels)[-(pause - PADDING):])
                before.extend(speech[cut:])
                speech = speech[:cut]
            emit(True)
            speech = []
        elif preview and not silent and elapsed >= next_preview:
            emit(False)
            next_preview = elapsed + 25
    if speech:
        emit(True)
    print(f"Speech segments: {number}, signal peak: {peak:.5f}", flush=True)


def main():
    p = argparse.ArgumentParser()
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--pid", type=int, help="Audio process ID, including child processes")
    group.add_argument("--file", help="Replay an audio file at 1x")
    group.add_argument("--suite", action="store_true", help="Measure caption latency on three synthetic clips")
    group.add_argument("--self-test", action="store_true", help="Play a quiet English sample, capture own PID")
    p.add_argument("--model", default="base.en", choices=["base.en", "small.en"])
    p.add_argument("--device", default="cuda", choices=["cuda", "cpu"])
    p.add_argument("--seconds", type=float, default=0, help="Time limit for PID capture, 0 until Ctrl+C")
    p.add_argument("--preview", action="store_true", help="Also decode incomplete phrases every 800 ms")
    p.add_argument("--review", action="store_true", help="Recheck uncertain final captions when idle")
    p.add_argument("--no-music-filter", action="store_true", help="Keep doubtful short background captions")
    p.add_argument("--game", choices=["1999"], help="Use game-specific spelling hints")
    p.add_argument("--compare", action="store_true", help="Also decode final clips without game hints and show differences")
    args = p.parse_args()
    if args.compare and not args.game:
        p.error("--compare requires --game 1999")
    try:
        hints = game_hints(args.game)
    except (OSError, ValueError) as exc:
        p.error(str(exc))
    if hints:
        print(f"Game {args.game} | final hints: {', '.join(hints)} | drafts: no hints", flush=True)
    if (args.pid is not None and args.pid <= 0) or args.seconds < 0:
        p.error("Invalid PID or duration")
    detector = Detector()
    model = load(args.model, args.device)
    recognize(model, np.zeros(RATE, dtype=np.float32))
    markers = {}
    if args.suite:
        parts = [np.zeros(RATE // 2, dtype=np.float32)]
        for i, name in enumerate(("lead", "polite", "candle"), 1):
            clip = audio(ROOT / "samples" / (name + ".wav"))
            active = np.flatnonzero(abs(clip) > max(abs(clip)) * .02)
            offset = sum(map(len, parts))
            markers[i] = ((offset + active[0]) / RATE, (offset + active[-1]) / RATE)
            parts.extend((clip, np.zeros(RATE // 2, dtype=np.float32)))
        args.track = np.concatenate(parts)
    jobs = Queue(maxsize=4)
    stop = Event()
    errors = []

    def submit(number, final, frames, voiced):
        if not final and not jobs.empty():
            return
        try:
            jobs.put_nowait((number, final, np.concatenate(frames), perf_counter(), voiced))
        except Full:
            print("Overload: dropped segment", number, flush=True)

    def produce():
        try:
            segment(source(args, stop), detector, submit, args.preview, with_evidence=True)
        except Exception as exc:
            errors.append(exc)
        finally:
            stop.set()

    start = perf_counter()
    producer = Thread(target=produce, daemon=True)
    producer.start()
    finals = 0
    first = set()
    try:
        while not stop.is_set() or not jobs.empty():
            try:
                number, final, samples, ready, voiced = jobs.get(timeout=0.1)
            except Empty:
                continue
            if not final and not jobs.empty():
                continue
            text, baseline = caption(model, samples, hints=hints, final=final, compare=args.compare,
                                     voiced_frames=voiced, music_filter=not args.no_music_filter,
                                     review=args.review, busy=lambda: not jobs.empty())
            now = perf_counter()
            if not text:
                if final:
                    print(f"[{now - start:5.2f}s #{number} skipped] No reliable caption", flush=True)
                continue
            if final and text:
                finals += 1
            timing = ""
            if number in markers and text:
                onset, end = markers[number]
                if number not in first:
                    timing += f" first_from_onset={1000 * (now - start - onset):.0f}ms"
                    first.add(number)
                if final:
                    timing += f" final_from_end={1000 * (now - start - end):.0f}ms"
            print(f"[{now - start:5.2f}s #{number} {'final' if final else 'draft'} "
                  f"+{1000 * (now - ready):.0f}ms{timing}] {text}", flush=True)
            if baseline:
                print(f"        [#{number} no hints] {baseline}", flush=True)
    except KeyboardInterrupt:
        print("Stopped")
    finally:
        stop.set()
        producer.join(timeout=2)
    if errors:
        raise errors[0]
    if args.self_test and not finals:
        raise SystemExit("Self-test did not produce a non-empty final caption.")
    if args.suite and finals != len(markers):
        raise SystemExit("Unexpected speech boundaries. Ignore latency estimates for this run.")


if __name__ == "__main__":
    main()
