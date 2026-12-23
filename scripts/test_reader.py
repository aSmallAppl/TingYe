"""Test only disposable stores and simulated model requests."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import json
from unittest.mock import MagicMock
import unittest
from unittest.mock import patch

from learning import Book
from reader_bridge import dispatch


class ReaderTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.dictionary = self.folder / "dict.sqlite"
        db = sqlite3.connect(self.dictionary)
        db.execute("CREATE TABLE words(term TEXT, phonetic TEXT, meaning TEXT, forms TEXT)")
        db.executemany("INSERT INTO words VALUES(?,?,?,?)",
                       [("run", "rʌn", "跑", ""), ("ran", "", "跑了", "0:run")])
        db.commit()
        db.close()
        self.game = Book(self.folder)
        self.addCleanup(self.game.db.close)
        self.game.save("run", "run", "Run!", "Game", b"original")
        self.place = dict(doc="a"*64, cfi="epubcfi(/6/2!/2/4:1)")
        self.entry = dict(word="ran", sentence="She ran.", title="Novel", chapter="One", **self.place)

    def call(self, op, **kwargs):
        return dispatch(dict(op=op, **kwargs), self.folder, self.dictionary)

    def test_shared(self):
        self.assertEqual(self.call("lookup", word="ran")["term"], "run")
        self.assertEqual(len(self.game.entries()), 1)
        entry = self.call("save", **self.entry)
        self.assertEqual(self.call("save", **self.entry), entry)
        self.assertEqual(len(self.game.entries()), 2)
        self.assertEqual(self.game.entries()[0][1:3], ("run", "ran"))
        self.call("level", term="run", level="known")
        rows = self.call("list")
        self.assertTrue(all(e["level"]=="known" for e in rows))
        self.assertEqual(rows[0]["places"], [self.place])
        self.assertTrue(rows[1]["audio"])
        self.assertFalse(self.call("unsave", id=rows[1]["id"], **self.place))
        self.assertTrue(self.call("unsave", id=entry["id"], **self.place))
        self.assertEqual(self.game.audio(rows[1]["id"]), b"original")
        self.assertEqual(len(self.game.entries()), 2)
        self.assertFalse(self.game.entries(active_only=True))
        self.assertEqual(self.call("list")[0]["places"], [self.place])
        self.assertEqual(self.call("lookup_save",**self.entry)["readState"],"known")
        self.assertFalse(self.game.in_notebook("run"))
        self.assertEqual(self.call("save",**self.entry)["readState"],"new")
        self.assertEqual(len(self.game.entries(active_only=True)),2)

    def test_ignore_name_preserves_examples_until_explicit_restore(self):
        name = dict(self.entry, word="Vertin", sentence="Hello, Vertin.")
        item = self.call("lookup_save", **name)
        term = item["term"]
        for skill, state in [("listen", "learning"), ("read", "learning"), ("read", "ignored")]:
            self.call("states", terms=[term], skill=skill, state=state)
        self.assertEqual(self.call("lookup_save", **name)["readState"], "ignored")
        self.assertFalse(self.game.in_notebook(term))
        self.assertNotIn(term, [e[1] for e in self.game.entries(active_only=True)])
        self.call("page_seen", counts={term:2}, source="Test", record=True)
        snapshot = self.call("study", prepare=True)
        word = next(w for w in snapshot["words"] if w["term"] == term)
        self.assertEqual((word["read"], word["listen"], word["seen"], word["hits"]),
                         ("ignored", "learning", 0, 2))
        self.assertEqual(set(word["plans"]), {"listen"})
        self.assertEqual(next(e for e in self.call("list") if e["id"] == item["id"])["places"], [self.place])
        self.assertEqual(self.call("save", **name)["readState"], "new")
        self.assertTrue(self.game.in_notebook(term))

    def test_multiple_locations_and_game_removal(self):
        i = self.call("save", **self.entry)["id"]
        self.call("save", **{**self.entry, "cfi":"epubcfi(/6/2!/2/8:1)"})
        self.assertEqual(len(self.call("list")[0]["places"]), 2)
        self.call("unsave", id=i, **self.place)
        self.assertEqual(len(self.call("list")[0]["places"]), 2)
        self.assertEqual(self.call("read_state",term="run"),"known")
        self.assertFalse(self.game.entries(active_only=True))
        self.game.delete_example(i)
        self.game.save("ice","ice","Ice.","Game")
        self.assertFalse(self.call("list")[0]["places"])

    def test_lookup_save(self):
        item = self.call("lookup_save", **self.entry)
        self.assertEqual(item["sources"], self.call("lookup", word="ran")["sources"])
        self.assertEqual(self.call("lookup_save", **self.entry)["id"], item["id"])
        self.assertEqual(self.call("list")[0]["places"], [self.place])
        self.assertNotIn("id", self.call("lookup_save", word="a whole passage"))
        self.assertEqual(len(self.game.entries()), 2)
        self.assertTrue(self.call("unsave", id=item["id"], **self.place))
        self.assertEqual(len(self.game.entries()), 2)
        self.assertFalse(self.game.entries(active_only=True))

    def test_reject_invalid_location(self):
        for doc in ("", "../private", "a"*65):
            with self.assertRaises(ValueError):
                self.call("save", **{**self.entry, "doc": doc})
        self.assertEqual(len(self.game.entries()), 1)

    def test_pdf_places(self):
        entry = dict(self.entry, cfi="pdf:25:74:82", chapter="第 25 页")
        saved = self.call("lookup_save", **entry)
        self.assertEqual(self.call("lookup_save", **entry)["id"], saved["id"])
        self.assertEqual(self.call("list")[0]["places"], [dict(self.place, cfi=entry["cfi"])])
        for bad in ("pdf:0:12:45", "pdf:23:-5:41", "pdf:1", "pdf:2:1:5x"):
            with self.assertRaises(ValueError):
                self.call("save", **dict(entry, cfi=bad))

    @patch("reader_bridge.load_profile", return_value=["https://example.invalid", "vision", "dummy"])
    @patch("learning.urllib.request.build_opener")
    def test_pdf_image_message(self, opener, profile):
        reply = MagicMock()
        reply.read.return_value = b'{"choices":[{"message":{"content":"ok"}}]}'
        opener.return_value.open.return_value.__enter__.return_value = reply
        fields = dict(question="解释公式", quote="截图", context="第 25 页")
        for bad in ("https://example.invalid/", "data:image/jpeg;base64,AA", "data:image/jpeg;base64,YQ=="):
            with self.assertRaises(ValueError):
                self.call("ask", **fields, image=bad)
        opener.assert_not_called()
        image = "data:image/jpeg;base64,/9j/2Q=="
        for name in ("explanation.dpapi", "vision.dpapi"):
            (self.folder / name).touch()
            self.assertEqual(self.call("ask", **fields, image=image), "ok")
            profile.assert_called_with(self.folder / name)
            body = json.loads(opener.return_value.open.call_args.args[0].data)
            content = body["messages"][-1]["content"]
            self.assertEqual(content[1], {"type":"image_url", "image_url":{"url":image}})
            self.assertEqual(json.loads(content[0]["text"])["question"], fields["question"])
        self.call("ask", **fields)
        profile.assert_called_with(self.folder / "explanation.dpapi")
        body = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertIsInstance(body["messages"][-1]["content"], str)

    def test_no_dictionary(self):
        self.dictionary.unlink()
        self.assertEqual(self.call("lookup", word="Wind")["term"], "wind")
        self.assertFalse(self.call("info")["dictionary"])

    @patch("reader_bridge.load_profile", return_value=["https://example.invalid", "fake", "dummy"])
    @patch("reader_bridge.explain", return_value="解释")
    def test_prompt(self, ask, profile):
        history = [dict(question=str(i), answer="a") for i in range(5)]
        history[-1]["quote"] = "She"
        self.call("lookup", word="ran")
        profile.assert_not_called()
        self.assertEqual(self.call("ask", question="为何", quote="did", context="She did.", history=history),"解释")
        self.assertEqual(ask.call_args.args[3:6], ("She did.", "did", "为何"))
        self.assertEqual([x[0] for x in ask.call_args.args[6]], ["3","4"])
        self.assertEqual([x[1] for x in ask.call_args.args[6]], ["did", "She"])
        self.assertTrue(ask.call_args.kwargs["reading"])


if __name__ == "__main__":
    unittest.main()
