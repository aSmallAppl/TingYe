"""Offline speech integration checks. No audible playback or real user data."""
from io import BytesIO
import time
import unittest
from unittest.mock import Mock
import wave

from desktop import QApplication
from player import Player
from speech import (Speech, RATE, UncutAudio, as_wave, encode_clip, decode_clip,
                    english_parts)
import numpy as np


class AudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_uncut_replay_includes_quiet_audio_and_ignores_clip_boundaries(self):
        raw = UncutAudio((np.full(RATE * 2, -.5), np.zeros(RATE * 13), np.full(RATE, .01)))
        (wav, ms), name = Speech().render("", raw, False, 1)
        self.assertEqual((ms, name), (15000, "连续原声"))
        with wave.open(BytesIO(wav)) as f:
            samples = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2")
        self.assertEqual(len(samples), RATE * 15)
        self.assertTrue(np.all(samples[:RATE] < 0))
        self.assertTrue(np.all(samples[RATE:-RATE] == 0))
        self.assertTrue(np.all(samples[-RATE:] > 0))

    def test_compress_and_tempo(self):
        samples = (.25 * np.sin(np.arange(RATE * 4) * 2 * np.pi * 440 / RATE)).astype('float32')
        encoded = encode_clip(samples)
        self.assertLess(len(encoded), 36000)
        pcm, rate = decode_clip(encoded)
        self.assertEqual(len(pcm), samples.size * 2)
        for speed in (.75, 1, 1.25):
            audio, ms = as_wave(pcm, rate, speed)
            self.assertAlmostEqual(ms, 4000 / speed, delta=65)
            with wave.open(BytesIO(audio)) as f:
                frame = np.frombuffer(f.readframes(f.getnframes()), dtype='<i2')
            peak = np.argmax(np.abs(np.fft.rfft(frame)))
            self.assertAlmostEqual(peak * rate / len(frame), 440, delta=3)

    def test_voice_fallback(self):
        words, examples = Mock(), Mock()
        examples.synthesize.side_effect = FileNotFoundError()
        words.synthesize.return_value = (bytes(6000), RATE)
        engine = Speech(words, examples)
        self.assertEqual(engine.render('Example.', None, False, 1)[1], '系统朗读')
        self.assertEqual(english_parts('含义：带路。'), '')
        self.assertEqual(english_parts('示例：Could you help me? 意思是你能帮帮我吗？'), 'Could you help me?')

    def test_real_voices_offline(self):
        player = Player()
        played = []
        player.output = lambda data, _, flags: (played.append(bytes(data)) if data else None) or 1
        try:
            for i, (text, word) in enumerate([('memories', True), ('Would you lead the way?', False)]):
                player.play(text, word=word)
                deadline = time.monotonic() + 20
                while len(played) <= i and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(.01)
                self.assertEqual(len(played), i + 1)
                with wave.open(BytesIO(played[-1])) as f:
                    self.assertEqual(f.getframerate(), 22050 if word else RATE)
                    frames = np.frombuffer(f.readframes(f.getnframes()), dtype='<i2')
                    self.assertGreater(np.abs(frames).max(), 500)
            self.assertEqual(player.engine.examples.engine.session.get_providers(), ['CPUExecutionProvider'])
            serial = player.serial
            player.stop()
            player.ready(serial, ((played[0], 100), 'stale'))
            self.assertEqual(len(played), 2)
        finally:
            player.close()
            player.worker.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
