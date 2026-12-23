"""Integration tests against disposable vocabulary databases only."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from learning import Book
from reader_bridge import dispatch


class StudyTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.lex = self.path / "test.sqlite"
        with closing(sqlite3.connect(self.lex)) as db:
            db.execute("CREATE TABLE words(term TEXT, phonetic TEXT, meaning TEXT, forms TEXT)")
            db.executemany("INSERT INTO words VALUES(?,?,?,?)",
                           [("run", "", "跑", ""), ("ran", "", "跑了", "0:run")])
            db.commit()
        self.place = dict(doc="b"*64, cfi="epubcfi(/6/2!/2/4:4)")
        self.entry = dict(word="ran", sentence="She ran.", title="Test", chapter="One", **self.place)

    def call(self, op, **payload):
        return dispatch(dict(op=op, **payload), self.path, self.lex)

    def change(self, state, skill="read", terms=("run",)):
        self.call("states", terms=list(terms), state=state, skill=skill)

    def seed(self, *terms):
        with closing(Book(self.path).db) as db, db:
            db.executemany("INSERT INTO entries(term,surface,sentence,source) VALUES(?,?,'','Book')",
                           [(t, t) for t in terms])

    def prepare(self):
        return self.call("study", prepare=True)

    def test_recent_manual_changes_include_unsaved_words_and_preserve_lookup_order(self):
        self.seed("tend","book")
        self.change("known", terms=["bank","light"])
        self.change("known", terms=["tend"])
        self.call("query_word", word="run")
        self.call("query_word", word="book")
        def recent():
            return [w["term"] for w in sorted(self.call("study")["words"],
                    key=lambda w: w["processed"], reverse=True)]
        self.assertEqual(recent(), ["run","tend","light","bank","book"])
        self.prepare()
        self.assertEqual(recent(), ["run","tend","light","bank","book"])
        self.call("states",terms=["light"],state="new",skill="read",collect=True)
        self.assertEqual(recent()[0], "light")
        self.assertIn("light",[r["term"] for r in self.call("list")])
        self.change("known",terms=["light"])
        self.call("states",terms=["light"],state="new",skill="read",collect=True)
        self.assertEqual(sum(e["term"]=="light" for e in self.call("list")),1)
        self.assertEqual(self.call("read_state",term="light"),"new")

    def test_manual_new_is_distinct_from_lookup_and_eligible_for_refill(self):
        self.call("lookup_save", **self.entry)
        self.change("new", "listen")
        word = self.call("study")["words"][0]
        self.assertEqual(word["read"], "new")
        self.assertFalse(word.get("confirmedNew"))
        self.change("new")
        self.call("states", terms=["unfamiliar"], skill="read", state="new", collect=True)
        self.call("lookup_save", **self.entry)
        self.change("known", "listen")
        snapshot = self.call("study")
        self.assertEqual({w["term"] for w in snapshot["words"] if w.get("confirmedNew")},
                         {"run", "unfamiliar"})
        self.assertFalse(snapshot["queue"])
        self.assertEqual(len(self.call("list")), 2)
        self.assertEqual(set(self.prepare()["refill"]["added"]), {"run", "unfamiliar"})

    def test_refill_orders_by_frequency_and_personal_need(self):
        self.seed("rare", "common", "basic", "personal")
        self.call("limits", fresh=3, total=10)
        with closing(sqlite3.connect(self.path/"frequency.sqlite")) as ranks, ranks:
            ranks.execute("CREATE TABLE ranks(term TEXT PRIMARY KEY,bnc,frq,oxford)")
            ranks.executemany("INSERT INTO ranks VALUES(?,?,?,?)",
                              [("rare",30000,0,0),("common",100,150,0),("basic",100,150,1)])
        with closing(Book(self.path).db) as db, db:
            for _ in range(3):
                db.execute("INSERT INTO lookup_events(entry_id) SELECT id FROM entries WHERE term='personal'")
        preview = self.call("study")
        self.assertEqual(preview["refill"]["pending"], 3)
        self.assertFalse(preview["queue"])
        result = self.prepare()
        self.assertEqual(result["refill"]["added"], ["personal","basic","common"])
        self.assertEqual([c["term"] for c in result["queue"]], result["refill"]["added"])
        self.assertEqual(self.call("read_state", term="rare"), "new")
        self.assertEqual(result["limits"]["started"], 0)
        self.assertEqual(self.call("study")["refill"]["today"], result["refill"]["added"])

    def test_refill_waits_for_learning_then_reserves_both_skills(self):
        self.call("limits", fresh=4, total=5)
        self.seed("one", "two", "three", "four")
        self.change("learning", terms=["a","b","c"])
        self.assertFalse(self.prepare()["refill"]["added"])
        self.call("grade", **self.call("study")["queue"][0], rating=4)
        self.change("learning", "listen", ["sound"])
        self.assertFalse(self.prepare()["refill"]["added"])
        with closing(Book(self.path).db) as db, db:
            db.execute("UPDATE review_logs SET stamp=datetime('now','localtime','-1 day')")
        result = self.prepare()
        self.assertEqual(len(result["refill"]["added"]), 1)
        self.assertEqual(result["refill"]["active"], 3)
        self.assertEqual(len(result["queue"]), 4)
        self.assertEqual(self.call("read_state",term="a"), "consolidating")

    def test_refill_respects_due_reviews_and_total(self):
        self.call("limits", fresh=2, total=2)
        self.change("learning", terms=["review"])
        self.call("grade", **self.call("study")["queue"][0], rating=4)
        self.seed("one","two")
        with closing(Book(self.path).db) as db, db:
            db.execute("UPDATE study_tracks SET due=0")
        self.assertFalse(self.prepare()["refill"]["added"])
        with closing(Book(self.path).db) as db, db:
            db.execute("UPDATE review_logs SET stamp=datetime('now','localtime','-1 day')")
        batch = self.prepare()
        self.assertEqual(len(batch["refill"]["added"]), 1)
        self.assertEqual(batch["queue"][0]["term"], "review")

    def test_refill_skips_paused_and_respects_switch(self):
        self.seed("known","ignored","paused","unrated","ordinary","run")
        self.change("known", terms=["known"])
        self.change("ignored", terms=["ignored"])
        self.change("learning", terms=["paused"])
        self.change("new", terms=["paused"])
        self.change("unknown", terms=["unrated"])
        self.call("page_seen", source="Test", counts={"ran":7},record=True)
        self.call("autofill", enabled=False)
        self.assertFalse(self.prepare()["queue"])
        self.call("autofill", enabled=True)
        self.call("limits",fresh=0,total=5)
        self.assertFalse(self.prepare()["queue"])
        self.call("limits",fresh=4,total=5)
        batch = self.prepare()
        self.assertEqual(batch["refill"]["added"], ["run","ordinary"])
        self.assertEqual(self.call("page_seen",source="Test", counts={"ran":1}), {"ran":"learning"})
        self.call("autofill", enabled=False)
        self.assertEqual(self.prepare()["queue"], batch["queue"])
        self.change("learning",terms=["paused"])
        self.assertEqual(self.call("read_state",term="paused"), "learning")

    def test_refill_concurrent_and_daily_cap(self):
        from concurrent.futures import ThreadPoolExecutor
        self.call("limits",fresh=2,total=6)
        self.seed("a","b","c","d","e")
        with ThreadPoolExecutor(2) as pool:
            batches = list(pool.map(lambda _: self.prepare(), range(2)))
        self.assertEqual(sum(len(b["refill"]["added"]) for b in batches), 2)
        self.assertEqual(batches[0]["queue"], batches[1]["queue"])
        self.change("new", terms=["a","b"])
        self.assertFalse(self.prepare()["queue"])
        with closing(Book(self.path).db) as db, db:
            db.execute("UPDATE study_refills SET day=date('now','localtime','-1 day')")
        self.assertEqual(self.prepare()["refill"]["added"], ["c","d"])

    def test_legacy_level_and_clip_survive_reopen(self):
        with closing(sqlite3.connect(self.path/"vocabulary.sqlite")) as db:
            db.executescript("""
            CREATE TABLE entries (id INTEGER PRIMARY KEY, term TEXT, surface TEXT, sentence TEXT,
                         source TEXT, created TEXT, UNIQUE(term,sentence,source));
            INSERT INTO entries VALUES(19,'run','ran','She ran.','Game','2025-11-12 12:00:00');
            CREATE TABLE clips(digest BLOB PRIMARY KEY, opus BLOB);
            INSERT INTO clips VALUES(x'01',x'02');
            CREATE TABLE entry_audio(entry_id INTEGER PRIMARY KEY, digest BLOB);
            INSERT INTO entry_audio VALUES(19,x'01');
            CREATE TABLE reader_levels(term TEXT PRIMARY KEY,level TEXT);
            INSERT INTO reader_levels VALUES('run','known');
            CREATE TABLE reader_places(entry_id INTEGER,doc TEXT,cfi TEXT,PRIMARY KEY(entry_id,doc,cfi));
            INSERT INTO reader_places VALUES(19,'old','anchor');
            """)
        self.assertEqual(self.call("study")["words"][0]["read"],"known")
        self.assertEqual(self.call("study")["words"][0]["hits"],0)
        self.assertEqual(self.call("list")[0]["places"],[dict(doc='old',cfi='anchor')])
        self.assertEqual(self.call("audio",id=19),"Ag==")
        self.call("lookup_save", **self.entry)
        self.assertEqual(self.call("study")["words"][0]["read"],"known")
        self.assertFalse(self.call("study")["queue"])

    def test_query_count_not_example_count(self):
        for _ in range(2):
            item = self.call("lookup_save", **self.entry)
        self.call("lookup",word="ran")
        self.assertEqual(len(self.call("list")),1)
        self.assertEqual(self.call("study")["words"][0]["hits"],2)
        self.assertEqual(len(self.call("history",term="run")["lookups"]),2)
        self.change("learning","read")
        self.change("learning","listen")
        self.call("note",term="run",body="my note")
        self.assertTrue(self.call("unsave",id=item["id"],**self.place))
        snap=self.call("study")
        word=snap["words"][0]
        self.assertEqual((word["read"],word["listen"],word["hits"],word["note"]),("known","learning",2,"my note"))
        self.assertEqual([c["skill"] for c in snap["queue"]],["listen"])
        self.assertEqual(len(self.call("history",term="run")["lookups"]),2)
        self.assertEqual(self.call("list")[0]["places"],[self.place])

    def test_reading_colors_use_read_track_without_changing_it(self):
        self.assertEqual(self.call("read_state",term="run"),"unknown")
        self.call("lookup_save",**self.entry)
        self.assertEqual(self.call("read_state",term="run"),"new")
        self.change("known","listen")
        for state in ("new","learning","known","ignored"):
            self.change(state)
            self.assertEqual(self.call("read_state",term="run"),state)
            colors=self.call("page_seen",counts={"ran":1,"run":2,"other":1},source="Book",record=False)
            self.assertEqual(colors,{"ran":state,"run":state})
            snapshot=self.call("study")["words"]
            self.assertEqual(len(snapshot),1)
            self.assertEqual((snapshot[0]["listen"],snapshot[0]["seen"]),("known",0))

    def test_exposure_never_grades(self):
        self.change("known")
        counts=dict(ran=3,run=2,other=7)
        self.assertEqual(self.call("map_words",counts=counts)["ran"],"run")
        for record in (True,False):
            self.call("page_seen",counts=counts,source="Test",record=record)
        snap=self.call("study")
        self.assertEqual(len(snap["words"]),1)
        self.assertEqual(snap["words"][0]["seen"],5)
        self.assertEqual(snap["words"][0]["reviews"],0)
        self.assertEqual(snap["words"][0]["read"],"known")

    def test_independent_cards_and_stale_replies(self):
        for skill in ("read","listen"):
            self.change("learning",skill)
        q=self.call("study")["queue"]
        self.assertEqual(len(q),2)
        self.call("grade",**q[0],rating=4)
        with self.assertRaises(ValueError):
            self.call("grade",**q[0],rating=1)
        self.assertEqual(self.call("study")["queue"],q[1:])
        self.change("known","listen")
        with self.assertRaises(ValueError):
            self.call("grade",**q[1],rating=1)
        w=self.call("study")["words"][0]
        self.assertEqual((w["read"],w["listen"],w["reviews"]),("consolidating","known",1))
        self.assertTrue(w["plans"]["read"] > 0)
        self.assertNotIn("listen",w["plans"])

    def test_quota_rollover_and_due_order(self):
        self.call("limits", fresh=1,total=2)
        self.change("learning",terms=["run","walk","jump"])
        q=self.call("study")["queue"]
        self.assertEqual(len(q),1)
        self.call("grade",**q[0],rating=1)
        self.assertFalse(self.call("study")["queue"])
        with closing(Book(self.path).db) as db,db:
            db.execute("UPDATE review_logs SET stamp=datetime('now','localtime','-1 day')")
            db.execute("UPDATE study_tracks SET due=0 WHERE term='run'")
        q=self.call("study")["queue"]
        self.assertEqual([c["term"] for c in q],["run","walk"])
        self.call("grade",**q[0],rating=3)
        self.call("grade",**q[1],rating=3)
        self.assertFalse(self.call("study")["queue"])
        self.assertEqual(self.call("study")["limits"]["done"],2)

    def test_manual_lookup_and_concurrent_notes(self):
        self.call("query_word",word="ran")
        self.call("query_word",word="run")
        self.assertEqual(len(self.call("list")),1)
        self.assertEqual(self.call("study")["words"][0]["hits"],2)
        self.call("note",term="run",body="原注")
        self.call("append_note",term="run",body="新增")
        with self.assertRaises(ValueError):
            self.call("note",term="run",previous="原注",body="旧窗口")
        self.assertEqual(self.call("study")["words"][0]["note"],"原注\n\n新增")

    def test_invalid_batch_rolls_back(self):
        with self.assertRaises(ValueError):
            self.change("known",terms=["ok",""])
        self.assertFalse(self.call("study")["words"])
        self.call("note",term="run",body="竞选")
        self.assertEqual(self.call("study")["words"][0]["note"],"竞选")
        self.call("note",term="run",body="")
        self.assertFalse(self.call("study")["words"])
