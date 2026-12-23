"""Exercise live segmentation with frame-accurate, scripted VAD decisions."""
import contextlib
import io
import unittest
from unittest.mock import Mock, patch

from live import Detector, FRAME, RATE, np, segment


def run_stream(levels, *, muted=0, preview=False):
    # Each frame has a unique value so any dropped or repeated samples show up.
    frames = np.repeat(np.arange(1, len(levels) + 1, dtype=np.float32) / 1000,
                       FRAME).reshape(-1, FRAME)
    frames[:muted] = 0
    events = []

    class Detector:
        index = 0

        def probability(self, frame):
            self.index += 1
            return levels[self.index - 1]

    detector = Detector()

    def collect(number, final, parts):
        events.append((number, final, detector.index, np.concatenate(parts)))

    with contextlib.redirect_stdout(io.StringIO()):
        segment(frames, detector, collect, preview)
    return frames.ravel(), events


class DetectorTest(unittest.TestCase):
    def test_state_rotates_after_warmup_without_replaying_frames(self):
        class State:
            def __init__(self):
                self.count = 0

            def probability(self, frame):
                self.count += 1
                return self.count

        with patch("live._VadState", State), patch.object(Detector, "WINDOW", 3):
            detector = Detector()
            frame = np.zeros(FRAME, dtype=np.float32)
            counts = [detector.probability(frame) for _ in range(10)]
        self.assertEqual(counts, [1, 2, 3, 4, 5, 6, 4, 5, 6, 4])

    def test_loud_effects_only_attenuate_detector_input_temporarily(self):
        with patch("live._VadState") as state:
            state.return_value.probability.side_effect = lambda frame: float(frame.max())
            detector = Detector()
            loud = np.ones(FRAME, dtype=np.float32)
            quiet = loud * .1
            self.assertAlmostEqual(detector.probability(loud), Detector.PEAK_LIMIT)
            self.assertLess(detector.probability(quiet), .1)
            for _ in range(detector.peaks.maxlen):
                value = detector.probability(quiet)
            self.assertAlmostEqual(value, .1)
            np.testing.assert_array_equal(loud, 1)
            np.testing.assert_allclose(quiet, .1)


class SegmentationTest(unittest.TestCase):
    def test_voice_evidence_is_local_to_each_preview_and_final(self):
        levels = [.92] * 96 + [.28] * 9 + [.55] * 4 + [.19] * 7 + [.90] * 4
        detector = Mock()
        detector.probability.side_effect = levels
        events = []
        frames = np.ones((len(levels), FRAME), dtype=np.float32)
        with contextlib.redirect_stdout(io.StringIO()):
            segment(frames, detector, lambda n, final, _, count: events.append((n, final, count)),
                    True, with_evidence=True)
        self.assertEqual(events[0], (1, False, 25))
        self.assertEqual([e for e in events if e[1]], [(1, True, 96), (2, True, 4)])

    def test_effect_in_pause_splits_without_losing_next_onset(self):
        # Two voices with a transition effect. Neither quiet stretch alone
        # reaches the usual 16 frames, even though the entire dip lasts 640 ms.
        gap = [.28] * 9 + [.55] * 4 + [.19] * 7
        levels = [.95] * 96 + gap + [.85] * 34
        samples, events = run_stream(levels, preview=True)
        finals = [event for event in events if event[1]]
        self.assertEqual([event[:3] for event in finals],
                         [(1, True, 116), (2, True, len(levels))])
        self.assertEqual(len(finals[0][3]), 104 * FRAME)
        np.testing.assert_array_equal(np.concatenate([e[3] for e in finals]), samples)
        self.assertEqual([e[2] for e in events if e[:2] == (2, False)], [141])

    def test_noisy_pause_requires_clear_lead_in_and_only_brief_interruption(self):
        gap = [.23] * 9 + [.55] * 4 + [.19] * 7
        for lead, middle in [
            ([.95] * 40, gap),                       # short line
            ([.6] * 96, gap),                        # uncertain lead-in
            ([.95] * 96, [.2] * 9 + [.9] + [.2] * 10),  # distinct speech
            ([.95] * 96, [.2] * 6 + [.55] * 8 + [.2] * 6),  # sustained reply
            ([.95] * 96, [.2] * 15),                 # ordinary brief pause
        ]:
            with self.subTest(lead=len(lead), peak=max(middle), length=len(middle)):
                samples, events = run_stream(lead + middle + [.95] * 25)
                self.assertEqual(len(events), 1)
                np.testing.assert_array_equal(events[0][3], samples)

    def test_weak_follow_up_is_retained_without_overlap(self):
        first = [1] * 30 + [0] * 16
        follow = [0] * 6 + [.22, .32, .08, .25, .19] + [.16] * 17 + [0] * 25
        samples, events = run_stream(first + follow)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0][:3], (1, True, len(first)))
        self.assertEqual(events[1][:3], (2, True, len(first) + len(follow)))
        np.testing.assert_array_equal(events[1][3], samples[38 * FRAME:-17 * FRAME])

    def test_weak_noise_cannot_start_or_extend_follow_up_window(self):
        weak = [.31, .20, .26, .20] * 4
        self.assertFalse(run_stream(weak)[1])
        strong = [1] * 25 + [0] * 16
        for noise in ([.49] + [0] * 6, [.23] * 20, [0] * 94 + weak):
            self.assertEqual(len(run_stream(strong + noise)[1]), 1)
        self.assertEqual(len(run_stream(strong + weak + [0] * 70 + weak)[1]), 2)

    def test_late_detection_recovers_exactly_three_seconds(self):
        samples, events = run_stream([.1] * 130 + [1] * 20)
        self.assertEqual(len(events), 1)
        np.testing.assert_array_equal(events[0][3], samples[130 * FRAME - 3 * RATE:])

    def test_skip_dead_air_without_cutting_quiet_onset(self):
        samples, events = run_stream([0] * 120 + [.1] * 12 + [1] * 20, muted=120)
        np.testing.assert_array_equal(events[0][3], samples[(120 - 8) * FRAME:])

    def test_adjacent_lines_split_without_overlapping_or_losing_samples(self):
        for voiced, pause in [(15, 16), (14, 25)]:
            with self.subTest(voiced=voiced, pause=pause):
                samples, events = run_stream([1] * voiced + [.1] * pause + [1] * 20)
                self.assertEqual(len(events), 2)
                self.assertEqual(events[0][:3], (1, True, voiced + pause))
                self.assertEqual(events[1][:3], (2, True, voiced + pause + 20))
                cut = (voiced + 8) * FRAME
                np.testing.assert_array_equal(events[0][3], samples[:cut])
                np.testing.assert_array_equal(events[1][3], samples[cut:])

    def test_pause_below_threshold_stays_in_one_clip(self):
        for voiced, pause in [(15, 15), (14, 24)]:
            with self.subTest(voiced=voiced, pause=pause):
                samples, events = run_stream([.1] * 60 + [1] * voiced + [0] * pause + [1] * 20)
                self.assertEqual(len(events), 1)
                np.testing.assert_array_equal(events[0][3], samples)

    def test_lookback_does_not_advance_preview_or_long_line_cutoff(self):
        samples, events = run_stream([.1] * 100 + [1] * 400, preview=True)
        self.assertEqual(events[0][:3], (1, False, 125))
        self.assertEqual(events[-2][:3], (2, False, 500))
        finals = [event for event in events if event[1]]
        self.assertEqual([event[2] for event in finals], [475, 500])
        self.assertEqual(len(finals[0][3]), 15 * RATE)
        np.testing.assert_array_equal(finals[1][3], samples[475 * FRAME:])


if __name__ == "__main__":
    unittest.main()
