"""Deterministic guard tests. No model or audio access needed."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from engine import RATE, ContextReview, caption, looping, np


HINTS = ("Vertin", "the Pax House", "the Timekeeper", "Urd")
CLIP = range(RATE)


def outputs(*items):
    model = Mock()
    model.transcribe.side_effect = [
        (iter([SimpleNamespace(text=text, tokens=[0] * length, avg_logprob=-.1)]), None)
        for text, length in items
    ]
    return model


def scored(*items):
    model = Mock()
    model.transcribe.side_effect = [
        (iter([SimpleNamespace(text=t, tokens=[0] * 5, avg_logprob=score)]), None)
        for t, score in items
    ]
    return model


class ContextReviewTest(unittest.TestCase):
    lines = ("Move it to me.", "There.", "The sea.", "Where this river flows.")
    joined = "Prove it to me, Adele, to see where this river flows."

    def feed(self, model, *, busy=None, gap=0, seconds=1):
        ctx = ContextReview()
        data = np.arange(4 * RATE * seconds, dtype=np.float32)
        for i, (samples, text) in enumerate(zip(np.split(data, 4), self.lines)):
            result = ctx.add(model, i * len(samples) + (gap if i >= 2 else 0),
                             samples, text, hints=HINTS, busy=busy)
            if i < 3:
                self.assertIsNone(result)
        return result

    def test_joins_audio_only_on_consensus(self):
        model = scored((self.joined, -.20), (self.joined.upper(), -.21))
        count, text, pcm = self.feed(model)
        self.assertEqual((count, text), (4, self.joined))
        np.testing.assert_array_equal(pcm, np.arange(4 * RATE))
        for call, width, pad in zip(model.transcribe.call_args_list, (3, 5), (2560, 5120)):
            self.assertEqual(call.kwargs["beam_size"], width)
            np.testing.assert_array_equal(call.args[0], np.pad(pcm, pad))

    def test_no_join_across_missing_audio_or_long_window(self):
        for options in (dict(gap=1), dict(seconds=5), dict(busy=lambda: True)):
            model = Mock()
            self.assertIsNone(self.feed(model, **options))
            model.transcribe.assert_not_called()

    def test_keep_originals_on_disagreement_truncation_or_busy(self):
        for other in ("Move it to me, Adele, to see where this river flows.",
                      "Where this river flows.", " ".join(self.lines)):
            self.assertIsNone(self.feed(scored((self.joined, -.2), (other, -.1))))
        for text, score in [(self.joined, -.7), ("Where this river flows.", -.1),
                            (" ".join(self.lines), -.1), (self.joined, float("nan"))]:
            self.assertIsNone(self.feed(scored((text, score))))
        self.assertIsNone(self.feed(scored((self.joined, -.2)), busy=Mock(side_effect=[False, True])))


class CaptionTest(unittest.TestCase):
    def test_music_fragments_do_not_flash_or_enter_history(self):
        for text in ("The...", "YOU", "and you.", "you, you", "I"):
            for final in (False, True):
                model = scored((text, -.91))
                self.assertEqual(caption(model, CLIP, final=final, voiced_frames=2), ("", None))
            self.assertEqual(caption(scored((text, -.91)), CLIP, music_filter=False)[0], text)

    def test_clear_reply_waits_for_final_and_sentences_are_untouched(self):
        model = scored(("You?", -.35), ("You?", -.35))
        self.assertEqual(caption(model, CLIP, final=False, voiced_frames=10)[0], "")
        self.assertEqual(caption(model, CLIP, voiced_frames=10)[0], "You?")
        for text in ("You must destroy it.", "The sea.", "The puppy", "Thank you!", "Victory!", "No!"):
            self.assertEqual(caption(scored((text, -.85)), CLIP, voiced_frames=1)[0], text)

    def test_speech_and_decoder_signals(self):
        def model(text, score):
            m = Mock()
            m.transcribe.return_value = (iter([SimpleNamespace(
                text=text, tokens=[1], avg_logprob=score, no_speech_prob=.85)]), None)
            return m
        self.assertEqual(caption(model("You", -.18), CLIP, voiced_frames=12)[0], "")
        self.assertEqual(caption(scored(("You", -.35)), CLIP, voiced_frames=2)[0], "")
        self.assertEqual(caption(model("Oh yeah.", -.85), CLIP, voiced_frames=2)[0], "")
        self.assertEqual(caption(model("Oh yeah.", -.85), CLIP, voiced_frames=12)[0], "Oh yeah.")

    def test_filter_covers_glossary_fallback_and_second_pass(self):
        m = scored(("You", -1.47), ("and you", -.89), ("and you", -.86))
        self.assertEqual(caption(m, CLIP, review=True, voiced_frames=4), ("", None))
        m = scored(("Vertin, the Pax House.", -.1), ("the", -.95))
        self.assertEqual(caption(m, CLIP, hints=HINTS, voiced_frames=1), ("", None))
        m = scored(("Hello!", -.25), ("you", -.90))
        self.assertEqual(caption(m, CLIP, hints=HINTS, compare=True), ("Hello!", None))

    def test_review_skips_drafts_confident_and_disabled(self):
        for final, review, score in [(False, True, -.9), (True, True, -.08), (True, False, -.9)]:
            model = scored(("Lead the way.", score))
            self.assertEqual(caption(model, CLIP, final=final, review=review, hints=HINTS)[0],
                             "Lead the way.")
            self.assertEqual(model.transcribe.call_count, 1)
            self.assertEqual(model.transcribe.call_args.kwargs["beam_size"], 1)

    def test_review_padding_and_consensus(self):
        samples = np.ones(RATE, dtype=np.float32)
        model = scored(("Don't look fast.", -.18), ("Don't look back.", -.09),
                       ("Don't look back!", -.11))
        self.assertEqual(caption(model, samples, review=True, hints=HINTS), ("Don't look back.", None))
        for call, width, pad in zip(model.transcribe.call_args_list, (1, 3, 5), (0, 2560, 5120)):
            self.assertEqual(call.kwargs["beam_size"], width)
            self.assertEqual(call.kwargs["max_new_tokens"], 22)
            np.testing.assert_array_equal(call.args[0], np.pad(np.ones(RATE), pad))
        np.testing.assert_array_equal(samples, np.ones(RATE))

    def test_disagreement_or_small_score_gain_keeps_first(self):
        for t, score in [("Different line.", -.05), ("Better?", -.39), ("Hey, " * 6, -.04),
                         ("...", -.04)]:
            model = scored(("Original.", -.3), ("Better.", -.15), (t, score))
            self.assertEqual(caption(model, CLIP, review=True)[0], "Original.")

    def test_very_uncertain_rechecks_without_glossary(self):
        model = scored(("Reluct!", -1.2), ("Relax! Come on.", -.65), ("Relax, come on!", -.7))
        self.assertEqual(caption(model, CLIP, review=True, hints=HINTS)[0], "Relax! Come on.")
        self.assertEqual([c.kwargs["hotwords"] for c in model.transcribe.call_args_list],
                         ["Vertin, the Pax House.", None, None])

    def test_review_yields_to_new_work(self):
        for checks in [[True], [False, True]]:
            model = scored(("First.", -.45), ("Second.", -.1))
            result = caption(model, CLIP, review=True, busy=Mock(side_effect=checks))
            self.assertEqual(result, ("First.", None))
            self.assertEqual(model.transcribe.call_count, len(checks))

    def test_optional_decode_failure_keeps_first(self):
        m = Mock()
        m.transcribe.side_effect = [
            (iter([SimpleNamespace(text="First.", tokens=[1], avg_logprob=-.6)]), None),
            RuntimeError("beam failed")]
        self.assertEqual(caption(m, CLIP, review=True), ("First.", None))

    def test_log_patterns(self):
        for phrase in ("Urd", "Urd's memories", "Urd’s memories, the Timekeeper",
                       "The Timekeeper, Urd's memories"):
            with self.subTest(phrase=phrase):
                self.assertTrue(looping("Other words. " + (phrase + ", ") * 25))

    def test_real_repetitions(self):
        for line in ("It's Vertin. Hey! Vertin!", "No, no, no!", "Go now! Go now!"):
            self.assertFalse(looping(line))

    def test_draft_skips_hints_and_suppresses_loop(self):
        m = outputs(("Urd, " * 5, 10))
        self.assertEqual(caption(m, CLIP, hints=HINTS, final=False, compare=True), ("", None))
        self.assertIsNone(m.transcribe.call_args.kwargs["hotwords"])

    def test_retry_once_even_in_compare_mode(self):
        m = outputs(("Urd's memories, " * 3, 15), ("Hey! Vertin!", 5))
        self.assertEqual(caption(m, CLIP, hints=HINTS, compare=True), ("Hey! Vertin!", None))
        self.assertEqual(m.transcribe.call_count, 2)
        first, second = m.transcribe.call_args_list
        self.assertEqual(first.kwargs["hotwords"], "Vertin, the Pax House.")
        self.assertEqual(first.kwargs["max_new_tokens"], 22)
        self.assertIsNone(second.kwargs["hotwords"])

    def test_suppress_both_invalid_outputs(self):
        m = outputs(("truncated", 22), ("Urd, " * 5, 11))
        self.assertEqual(caption(m, CLIP, hints=HINTS), ("", None))

    def test_compare_does_not_print_bad_baseline(self):
        m = outputs(("Vertin.", 3), ("button, " * 4, 9))
        self.assertEqual(caption(m, CLIP, hints=HINTS, compare=True), ("Vertin.", None))

    def test_glossary_echo(self):
        m = outputs(("Vertin, the Pax House.", 9), ("Hey!", 2))
        self.assertEqual(caption(m, CLIP, hints=HINTS), ("Hey!", None))


if __name__ == "__main__":
    unittest.main()
