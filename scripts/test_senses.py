"""Offline tests, with no GPU, network, or user vocabulary required."""
from contextlib import closing, nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import frequency
import sense_engine
import sense_router


class FrequencyTests(unittest.TestCase):
    def test_rank_merge_and_stable_lists(self):
        with tempfile.TemporaryDirectory() as folder:
            csv = Path(folder) / "ecdict.csv"
            csv.write_text("word,bnc,frq,oxford,exchange\nrun,51,72,,\n"
                           "running,89,64,1,0:run\nbank,58,0,,\nrare,11000,,,\nbe,2,2,1,\nare,44037,,,\n", "utf8")
            frequency.build(csv)
            with closing(frequency.open_ranks(csv)) as db:
                self.assertEqual(frequency.label(db,"run"),"BNC #51 · FRQ #64 · 牛津核心")
                self.assertEqual(frequency.label(db,"absent"),"")
                self.assertEqual(frequency.label(db,"are","are"),"be · BNC #2 · FRQ #2 · 牛津核心")
                self.assertTrue(frequency.label(db,"run","running").startswith("run · "))
            self.assertEqual(frequency.checklist(csv,"bnc"),[("be",2),("run",51),("bank",58)])
            self.assertEqual(frequency.checklist(csv,"frq"),[("be",2),("run",64)])
            self.assertEqual(frequency.checklist(csv,"oxford"),[("be",None),("run",None)])
            with self.assertRaises(ValueError):
                frequency.checklist(csv,"unknown")


class SenseTests(unittest.TestCase):
    def test_word_boundaries(self):
        self.assertEqual(sense_engine.mark_target("it","It is late."),"[It] is late.")
        for phrase in ("It made it.", "Sit down."):
            with self.assertRaises(ValueError):
                sense_engine.mark_target("it",phrase)

    def test_lemma_and_abstain(self):
        word = dict(term="run",sources=[dict(code="oald9", articles=[
            dict(head="running",senses=[]),
            dict(head="run",senses=[dict(pos="verb",zh="跑",en="move fast")])])])
        client = Mock()
        client.choose.return_value = (0, None)
        ctx = sense_router.Context(word, "running", "She is running.")
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(sense_router, "inference_slot", return_value=nullcontext()), \
             patch.object(sense_router, "worker", return_value=nullcontext(client)):
            result = sense_router.choose(Path(folder),ctx,"local")
            self.assertEqual(result["pick"],0)
            self.assertEqual(result["head"],"run")
            self.assertIn("跑",result["options"][0])
            self.assertEqual(client.choose.call_args.args[1],"She is [running].")
            client.choose.return_value = (2, None)
            with self.assertRaises(ValueError):
                other = sense_router.Context(word, "running", "He is running.")
                sense_router.choose(Path(folder),other,"local")
