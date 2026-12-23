"""Shared local model loader. Never download weights or switch device implicitly."""
import os
from difflib import SequenceMatcher
from math import isfinite
from pathlib import Path
import re
import sys
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1] / ".runtime"
sys.path[:0] = [str(ROOT / d) for d in ("lib", "gpu", "capture")]
os.environ["HF_HUB_OFFLINE"] = "1"
_dlls = []
if os.name == "nt":
    for path in (ROOT / "gpu/nvidia").glob("*/bin"):
        _dlls.append(os.add_dll_directory(str(path)))
        os.environ["PATH"] = str(path) + os.pathsep + os.environ["PATH"]

import av
import numpy as np
from faster_whisper import WhisperModel

RATE = 16000


def load(name, device):
    path = ROOT / "models" / name
    for file in ("config.json", "tokenizer.json", "vocabulary.txt", "model.bin"):
        if not (path / file).is_file():
            raise FileNotFoundError(f"Run python scripts/fetch.py {name} first")
    precision = "int8_float16" if device == "cuda" else "int8"
    model = WhisperModel(str(path), device=device, compute_type=precision,
                         local_files_only=True, cpu_threads=4)
    print(name, model.model.device, model.model.compute_type, flush=True)
    return model


def audio(path):
    # PyAV 19 no longer accepts the metadata_errors option used by faster-whisper.
    resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE)
    blocks = []
    with av.open(Path(path)) as source:
        for frame in source.decode(audio=0):
            blocks.extend(out.to_ndarray().ravel() for out in resampler.resample(frame))
        blocks.extend(out.to_ndarray().ravel() for out in resampler.resample(None))
    if not blocks:
        raise ValueError(f"Empty audio: {path}")
    return np.concatenate(blocks)


def game_hints(game):
    if not game:
        return None
    if game != "1999":
        raise ValueError(f"Unknown game profile: {game}")
    path = ROOT.parent / "profiles" / f"{game}.txt"
    words = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    if not words:
        raise ValueError(f"Empty game profile: {path}")
    return tuple(dict.fromkeys(words))


def hint_text(hints, seconds):
    if not hints:
        return None
    terms = hints[:2] if seconds < 4 else hints
    return ", ".join(terms) + "."


def looping(text):
    # Compare within one decode only. Normal calls such as "Vertin! Hey! Vertin!"
    # and a repeated line in another audio segment should both survive.
    words = re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower().replace("’", "'"))
    for width in range(1, min(12, len(words) // 3) + 1):
        repeats = 4 if width == 1 else 3
        for start in range(len(words) - width * repeats + 1):
            phrase = words[start:start + width]
            if words[start:start + width * repeats] == phrase * repeats:
                return True
    return False


class Candidate(NamedTuple):
    text: str
    score: float
    no_speech: float = 0.0


def decode_once(model, samples, prompt, *, beam=1, padding_ms=0):
    # Leave headroom for contractions, spelling and punctuation, even on short calls.
    seconds = len(samples) / RATE
    budget = min(192, 12 + int(10 * seconds))
    if padding_ms:
        samples = np.pad(samples, RATE * padding_ms // 1000)
    segments, _ = model.transcribe(
        samples, language="en", task="transcribe", beam_size=beam, temperature=0.0,
        condition_on_previous_text=False, without_timestamps=True, vad_filter=False,
        hotwords=prompt, max_new_tokens=budget,
    )
    parts = []
    total = count = 0
    no_speech = 0.0
    for segment in segments:
        if len(segment.tokens) >= budget:
            return None
        parts.append(segment.text.strip())
        no_speech = max(no_speech, getattr(segment, "no_speech_prob", 0.0))
        count += len(segment.tokens)
        total += len(segment.tokens) * segment.avg_logprob
    text = " ".join(parts).strip()
    if not text or not count or looping(text):
        return None
    if prompt:
        # Reject a verbatim recitation of the entire glossary.
        normalize = lambda s: re.findall("[a-z0-9]+", s.lower())
        if "," in prompt and normalize(text) == normalize(prompt):
            return None
    return Candidate(text, total / count, no_speech)


def _words(text):
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower().replace("’", "'"))


def _review(model, samples, prompt, first, busy):
    # Scores are decoding heuristics, not calibrated probabilities. Short
    # calls are sensitive to the start position even at a fairly good score.
    threshold = -.15 if len(samples) <= 2.5 * RATE else -.30
    if not isfinite(first.score) or first.score > threshold:
        return first
    if first.score < -.8:
        # Distrust the glossary on very uncertain audio.
        prompt = None
        attempts = ((5, 0), (3, 400))
    else:
        attempts = ((3, 160), (5, 320))
    original = _words(first.text)
    alternatives = []
    for beam, pad in attempts:
        if busy and busy():
            return first
        other = decode_once(model, samples, prompt, beam=beam, padding_ms=pad)
        if not other or not isfinite(other.score):
            return first
        words = _words(other.text)
        if not words or words == original:
            return first
        alternatives.append(other)
    left, right = alternatives
    match = SequenceMatcher(None, _words(left.text), _words(right.text), autojunk=False)
    if match.ratio() < .85 or (left.score + right.score) / 2 < first.score + .04:
        return first
    return max(alternatives, key=lambda c: c.score)


_FRAGMENTS = {"the", "a", "an", "and", "to", "of", "in", "i", "you", "it", "so"}


def music_fragment(candidate, voiced_frames, final):
    """Check the entire hypothesis, never strip words out of a longer line."""
    words = _words(candidate.text)
    if not 1 <= len(words) <= 2:
        return False
    weak = voiced_frames is not None and voiced_frames < 5  # under 160 ms
    if all(w in _FRAGMENTS for w in words):
        # Delay bare function words until the next preview or final. A clear
        # standalone "You?" can still be a perfectly valid reply.
        if not final or candidate.score < -.60 or candidate.no_speech >= .50:
            return True
        return weak and (candidate.score < -.25 or candidate.no_speech >= .10)
    # More conservative for short replies and names. A weak detector alone
    # must not erase calls like "Victory!" under battle effects.
    return (weak and candidate.no_speech >= .70 and candidate.score < -.65)


def caption(model, samples, *, hints=None, final=True, compare=False, review=False, busy=None,
            music_filter=True, voiced_frames=None):
    prompt = hint_text(hints, len(samples) / RATE) if final else None
    first = decode_once(model, samples, prompt)
    if not first:
        first = decode_once(model, samples, None) if prompt else None
        if not first or (music_filter and music_fragment(first, voiced_frames, final)):
            return "", None
        return first.text, None
    chosen = first
    if final and review:
        try:
            chosen = _review(model, samples, prompt, first, busy)
        except (RuntimeError, MemoryError):
            # A failed optional beam search must not end a live session.
            chosen = first
    if music_filter and music_fragment(chosen, voiced_frames, final):
        if chosen is first or music_fragment(first, voiced_frames, final):
            return "", None
        chosen = first
    if compare and prompt:
        plain = decode_once(model, samples, None)
        if (plain and plain.text != chosen.text
                and not (music_filter and music_fragment(plain, voiced_frames, final))):
            return chosen.text, plain.text
    return chosen.text, None


def recognize(model, samples, *, hints=None):
    return caption(model, samples, hints=hints)[0]


class ContextReview:
    """Re-decode contiguous final clips only. Never feed revisions back as input."""

    def __init__(self):
        self.parts = []
        self.end = None

    def add(self, model, start, samples, text, *, hints=None, busy=None):
        words = _words(text)
        if start != self.end or not words:
            self.parts.clear()
        self.end = start + len(samples)
        if not words:
            return None
        self.parts.append((start, samples, words))
        while self.parts and (len(self.parts) > 4 or self.end - self.parts[0][0] > 12 * RATE):
            self.parts.pop(0)
        # Wait for a continuation after a short fragment. A single short
        # exclamation at the end is easily lost in longer, unrelated speech.
        if (len(self.parts) < 3 or len(words) < 2
                or not any(len(w) <= 3 for _, _, w in self.parts[:-1])):
            return None
        original = [word for _, _, part in self.parts for word in part]
        if len(original) < 8 or (busy and busy()):
            return None
        audio = np.concatenate([part for _, part, _ in self.parts])
        prompt = hint_text(hints, len(audio) / RATE)
        left = decode_once(model, audio, prompt, beam=3, padding_ms=160)
        if not left or not isfinite(left.score) or left.score < -.32:
            return None
        revised = _words(left.text)
        # Keep the final phrase and substantial evidence from the beginning.
        # Reject short summaries, glossary continuations and punctuation-only edits.
        if (revised == original or revised[-2:] != original[-2:]
                or not .8 * len(original) <= len(revised) <= 1.2 * len(original)
                or not set(original[:3]).intersection(revised[:3])
                or SequenceMatcher(None, original, revised, autojunk=False).ratio() < .60
                or (busy and busy())):
            return None
        right = decode_once(model, audio, prompt, beam=5, padding_ms=320)
        if (not right or not isfinite(right.score) or right.score < -.32
                or revised != _words(right.text)):
            return None
        count = len(self.parts)
        self.parts.clear()
        return count, max((left, right), key=lambda c: c.score).text, audio
