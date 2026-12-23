"""Local dictionary integration. Never modify the user's word book or play sound."""
import base64
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from learning import Lexicon
import oxford
from reader_bridge import dispatch


class FallbackTest(unittest.TestCase):
    def test_optional_index_missing_or_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            legacy = folder/"ecdict.sqlite"
            with closing(sqlite3.connect(legacy)) as db:
                db.execute("CREATE TABLE words(term TEXT, ipa TEXT, meaning TEXT, forms TEXT)")
                db.execute("INSERT INTO words VALUES('now','', '现在','')")
                db.commit()
            for broken in (False, True):
                if broken:
                    (folder/"oxford.sqlite").write_bytes(b"bad")
                with closing(Lexicon(legacy)) as lex:
                    self.assertEqual(lex.lookup("Now!"), ("now", "", "现在"))
                    self.assertEqual(lex.describe("now")["sources"][0]["code"], "ecdict")


@unittest.skipUnless(oxford.INDEX.exists(), "local Oxford index not installed")
class OxfordTest(unittest.TestCase):
    def test_priority_and_examples(self):
        info = dispatch({"op": "lookup", "word": "Unanimous."})
        zh, en = info["sources"][:2]
        self.assertEqual([zh["code"], en["code"]], ["oald9", "student"])
        s = zh["articles"][0]["senses"][0]
        self.assertTrue(s["en"] and s["zh"] and s["examples"][0][1])
        self.assertIn(s["zh"], info["meaning"])
        self.assertTrue(en["articles"][0]["senses"][0]["en"])
        self.assertNotIn("<script", str(info))

    def test_morphology_and_fallback(self):
        with closing(Lexicon(oxford.ECDICT)) as lex:
            self.assertEqual(lex.describe("are")["sources"][0]["articles"][0]["head"], "be")
            if lex.db:
                self.assertEqual(lex.lookup("memories")[0], "memory")
                self.assertEqual(lex.describe("went")["term"], "go")
                self.assertEqual(lex.describe("went")["phonetic"], "went")
                self.assertIn("带路", lex.lookup("lead the way")[2])

    def test_local_media(self):
        from speech import decode_clip
        voices = dispatch({"op":"lookup","word":"unanimous"})["voices"]
        self.assertEqual(set(voices), {"gb","us"})
        for name in voices.values():
            b = base64.b64decode(dispatch({"op":"dictionary_media","name":name}))
            self.assertGreater(len(decode_clip(b, "mp3")[0]), 1024)
        result = dispatch({"op":"lookup","word":"apple"})
        pic = result["sources"][0]["articles"][0]["pictures"][-1]
        jpg = base64.b64decode(dispatch({"op":"dictionary_media","name":pic}))
        self.assertTrue(jpg.startswith(bytes((255,216))))
        with self.assertRaises(ValueError):
            dispatch({"op":"dictionary_media","name":"../data/settings.json"})


if __name__ == "__main__":
    unittest.main()
