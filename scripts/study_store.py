"""Local vocabulary profiles. Source examples, lookups and scheduled recall are independent."""
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3
from contextlib import closing

import frequency
import sys

ROOT = Path(__file__).resolve().parent
STATES = ("unknown", "new", "learning", "consolidating", "known", "ignored")
SKILLS = ("read", "listen")
TOKEN = re.compile(r"[a-z]+(?:['-][a-z]+)*")
LOCAL_DAY = "date('now','localtime')"


def init(db):
    # Older clients keep their original entries, audio, locators and reader_levels.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='study_recent'").fetchone():
        return
    try:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS reader_levels(term TEXT PRIMARY KEY, level TEXT);
        CREATE TABLE IF NOT EXISTS study_tracks(
          term TEXT, skill TEXT, state TEXT NOT NULL, due INTEGER, card TEXT,
          rev INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(term,skill));
        INSERT OR IGNORE INTO study_tracks(term,skill,state)
          SELECT term,'read',level FROM reader_levels WHERE level IN ('learning','known');
        CREATE TABLE IF NOT EXISTS lookup_events(
          entry_id INTEGER, surface TEXT, cfi TEXT, stamp TEXT DEFAULT (datetime('now','localtime')));
        CREATE INDEX IF NOT EXISTS lookup_by_entry ON lookup_events(entry_id);
        CREATE TRIGGER IF NOT EXISTS lookup_cleanup AFTER DELETE ON entries
            BEGIN DELETE FROM lookup_events WHERE entry_id=old.id; END;
        CREATE TABLE IF NOT EXISTS word_notes(term TEXT PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS review_logs(
          term TEXT, skill TEXT, rating INTEGER, stamp TEXT DEFAULT (datetime('now','localtime')),
          first_review INTEGER, log TEXT);
        CREATE INDEX IF NOT EXISTS reviews_by_term ON review_logs(term,skill);
        CREATE INDEX IF NOT EXISTS reviews_by_date ON review_logs(stamp);
        CREATE TABLE IF NOT EXISTS encounters(
          term TEXT, source TEXT, day TEXT, times INTEGER, PRIMARY KEY(term,source,day));
        CREATE TABLE IF NOT EXISTS study_limits(id INTEGER PRIMARY KEY, fresh INTEGER, total INTEGER);
        INSERT OR IGNORE INTO study_limits(id,fresh,total) VALUES(1,10,60);
        """)
        # Check again under the write lock in case two windows upgraded together.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='study_refills'").fetchone():
            db.execute("ALTER TABLE study_limits ADD COLUMN autofill INTEGER NOT NULL DEFAULT 1")
            db.execute("ALTER TABLE study_tracks ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE study_tracks SET paused=1 WHERE state='new' AND card IS NOT NULL")
            db.execute("CREATE TABLE study_refills(day TEXT, term TEXT, PRIMARY KEY(day,term))")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='study_recent'").fetchone():
            # One row per word. A sequence breaks ties even for a batch in the same second.
            db.execute("""CREATE TABLE study_recent(
                seq INTEGER PRIMARY KEY, term TEXT UNIQUE, action TEXT, stamp TEXT DEFAULT (datetime('now','localtime')))""")
            # Older state changes have no timestamp. Preserve their relative order without
            # inventing dates, and use the first saved example where one exists.
            db.execute("""INSERT INTO study_recent(term,action,stamp)
                SELECT term,'read',NULL FROM reader_levels ORDER BY rowid""")
            db.execute("""INSERT OR REPLACE INTO study_recent(term,action,stamp)
                SELECT term,'add',min(created) FROM entries GROUP BY term ORDER BY min(created),min(id)""")
            db.execute("""CREATE TRIGGER study_first_entry AFTER INSERT ON entries
                BEGIN INSERT OR IGNORE INTO study_recent(term,action) VALUES(new.term,'add'); END""")
        db.commit()
    except Exception:
        db.rollback()
        raise


def lookup(db, rowid, surface, cfi=""):
    db.execute("INSERT INTO lookup_events(entry_id,surface,cfi) VALUES(?,?,?)", (rowid, surface, cfi))


def read_state(db, term):
    row = db.execute("SELECT state FROM study_tracks WHERE term=? AND skill='read'", (term,)).fetchone()
    if row:
        return row[0]
    return "new" if db.execute("SELECT 1 FROM entries WHERE term=? LIMIT 1",(term,)).fetchone() else "unknown"


def restore_word(db, term):
    # Only an explicit add should undo mastery or an ignore decision.
    if read_state(db, term) in ("known", "ignored"):
        level(db, term, "read", "new")


def tracked(db):
    levels = dict(db.execute("SELECT DISTINCT term,'new' FROM entries"))
    levels.update(db.execute("SELECT term,state FROM study_tracks WHERE skill='read'"))
    return levels


def terms_for(lex, forms):
    # Use exactly the same inflection rules as a click, without unpacking Oxford articles.
    return {f: lex._ecdict(f)[0] for f in forms if isinstance(f, str)
            and len(f) <= 80 and TOKEN.fullmatch(f)}


def encounter(db, source, mapping, counts, levels):
    hits = Counter()
    for form, term in mapping.items():
        if term in levels and levels[term] != "ignored" and type(counts.get(form)) is int and 0 < counts[form] <= 10000:
            hits[term] += counts[form]
    if hits:
        with db:
            db.executemany("""INSERT INTO encounters VALUES(?,?,date('now','localtime'),?)
                ON CONFLICT(term,source,day) DO UPDATE SET times=times+excluded.times""",
                ((term, source, n) for term, n in hits.items()))


def observe_line(db, lex, source, text):
    # Only look up this line's terms, even with a large personal library.
    counts = Counter(TOKEN.findall(text.casefold().replace("’", "'")))
    mapping = terms_for(lex, counts)
    if not mapping:
        return
    terms = list(set(mapping.values()))
    slots = ','.join('?' for _ in terms)
    levels = dict(db.execute(f"SELECT DISTINCT term,'new' FROM entries WHERE term IN ({slots})", terms))
    levels.update(db.execute(f"SELECT term,state FROM study_tracks WHERE skill='read' AND term IN ({slots})", terms))
    encounter(db, source, mapping, counts, levels)


def level(db, term, skill, state, *, automatic=False):
    if skill not in SKILLS or state not in STATES or state == 'consolidating':
        raise ValueError("请选择有效的学习状态")
    # Pausing a card preserves its FSRS history. Resuming puts it back in the queue.
    due = 0 if state == "learning" else None
    db.execute("""INSERT INTO study_tracks(term,skill,state,due) VALUES(?,?,?,?)
       ON CONFLICT(term,skill) DO UPDATE SET state=excluded.state, rev=rev+1,
       paused=excluded.state='new' AND (paused OR due IS NOT NULL OR card IS NOT NULL),
       due=CASE WHEN excluded.due IS NOT NULL AND due IS NOT NULL THEN due ELSE excluded.due END""",
       (term, skill, state, due))
    if not automatic:
        db.execute("INSERT OR REPLACE INTO study_recent(term,action) VALUES(?,?)", (term, skill))
    if skill == "read":
        db.execute("INSERT OR REPLACE INTO reader_levels VALUES(?,?)",
                   (term, 'known' if state == 'known' else 'learning'))


def quotas(db):
    fresh, total = db.execute("SELECT fresh,total FROM study_limits WHERE id=1").fetchone()
    done, started = db.execute(f"""SELECT count(*),coalesce(sum(first_review),0)
        FROM review_logs WHERE stamp >= {LOCAL_DAY}""").fetchone()
    return dict(fresh=fresh, total=total, done=done, started=started)


def queue(db, limits, now):
    slots = max(0, limits["total"] - limits["done"])
    fresh = max(0, limits["fresh"] - limits["started"])
    cards = []
    for term, skill, rev, first in db.execute("""SELECT term,skill,rev,card IS NULL FROM study_tracks
            WHERE due<=? ORDER BY card IS NULL, due, rowid""", (now,)):
        if first and fresh <= 0:
            continue
        if len(cards) >= slots:
            break
        cards.append(dict(term=term, skill=skill, rev=rev))
        fresh -= first
    return cards


def grade(db, term, skill, rev, rating):
    if str(ROOT / 'vendor') not in sys.path:
        sys.path.insert(0, str(ROOT / 'vendor'))
        sys.path.append(str(ROOT.parent / ".runtime/lib"))
    from fsrs import Card, Rating, Scheduler, State
    if type(rating) is not int or rating not in (1, 2, 3, 4):
        raise ValueError("请选择本次回忆结果")
    with db:
        db.execute("BEGIN IMMEDIATE")
        now = datetime.now(timezone.utc)
        row = db.execute("""SELECT card FROM study_tracks WHERE term=? AND skill=?
                    AND rev=? AND due<=?""", (term, skill, rev, now.timestamp())).fetchone()
        if not row:
            raise ValueError("这张卡片已更新，请重新打开今日复习")
        limits = quotas(db)
        if limits['done'] >= limits['total'] or (not row[0] and limits['started'] >= limits['fresh']):
            raise ValueError("已达到今日上限")
        card = Card.from_json(row[0]) if row[0] else Card(due=now)
        card, log = Scheduler().review_card(card, Rating(rating), review_datetime=now)
        state = "consolidating" if card.state == State.Review else "learning"
        due = int(card.due.timestamp())
        db.execute("""UPDATE study_tracks SET state=?,due=?,card=?,rev=rev+1
                   WHERE term=? AND skill=?""", (state, due, card.to_json(), term, skill))
        db.execute("""INSERT INTO review_logs(term,skill,rating,first_review,log)
                   VALUES(?,?,?,?,?)""", (term, skill, rating, row[0] is None, log.to_json()))
    return due


def rank_candidates(candidates, dictionary):
    # Common words get a head start, but personal lookups can outweigh corpus rank.
    ranks = {}
    try:
        index = frequency.open_ranks(dictionary) if dictionary else None
        if index is not None:
            with closing(index):
                for start in range(0, len(candidates), 500):
                    terms = [w["term"] for w in candidates[start:start+500]]
                    slots = ",".join("?" for _ in terms)
                    for term, bnc, frq, core in index.execute(
                            f"SELECT term,bnc,frq,oxford FROM ranks WHERE term IN ({slots})", terms):
                        ranks[term] = 2 * bool(core) + sum(
                            3 / (1 + rank / 3000) for rank in (bnc, frq) if rank)
    except (sqlite3.Error, OSError):
        ranks.clear()  # The frequency index is optional.
    def priority(w):
        score = ranks.get(w["term"], 0) + 3 * min(w["hits"], 5) + 0.5 * min(w["seen"], 10)
        return (-score, w["created"] or "", w["term"])
    return sorted(candidates, key=priority)


def plan_refill(db, words, limits, now, prepare, dictionary):
    # Only opening today's review can promote a word. Other views preview the count.
    enabled = bool(db.execute("SELECT autofill FROM study_limits WHERE id=1").fetchone()[0])
    day = db.execute(f"SELECT {LOCAL_DAY}").fetchone()[0]
    today = [r[0] for r in db.execute("SELECT term FROM study_refills WHERE day=? ORDER BY rowid", (day,))]
    active = sum(w["read"] == "learning" and "read" in w["plans"] for w in words.values())
    target = limits["fresh"]
    threshold = target // 2
    added = []
    pending = 0
    if enabled and active <= threshold and target > len(today):
        # Both skills share quotas. Reserve places for existing cards before adding any.
        due, first = db.execute("""SELECT count(*),count(*)-count(card)
            FROM study_tracks WHERE due<=?""", (now,)).fetchone()
        room = min(target - active, target - len(today), target - limits["started"] - first,
                   limits["total"] - limits["done"] - due)
        if room > 0:
            used = set(today)
            candidates = [w for w in words.values() if w["read"] == "new" and "created" in w
                          and not w.get("paused") and w["term"] not in used]
            pending = min(room, len(candidates))
            if prepare and pending:
                for w in rank_candidates(candidates, dictionary)[:pending]:
                    term = w["term"]
                    level(db, term, "read", "learning", automatic=True)
                    db.execute("INSERT INTO study_refills(day,term) VALUES(?,?)", (day, term))
                    w["read"] = "learning"
                    w["plans"]["read"] = 0
                    added.append(term)
                active += len(added)
                pending = 0
    return dict(enabled=enabled, active=active, threshold=threshold, pending=pending,
                today=today + added, added=added)


def snapshot(db, *, prepare=False, dictionary=None):
    words = {}
    def get(term):
        return words.setdefault(term, dict(term=term, read="unknown", listen="unknown", hits=0, seen=0,
                                          reviews=0, misses=0, plans={}, note=""))
    for term, created in db.execute("SELECT term,min(created) FROM entries GROUP BY term"):
        get(term).update(read="new", created=created)
    for term, skill, state, due, paused in db.execute("SELECT term,skill,state,due,paused FROM study_tracks"):
        # A lookup creates an example, while an explicit decision creates a reading track.
        if skill == "read" and state == "new":
            get(term)["confirmedNew"] = True
        if skill == "read" and paused:
            get(term)["paused"] = True
        get(term)[skill] = state
        if due is not None:
            get(term)["plans"][skill] = due
    for term, seq, action, stamp in db.execute("SELECT term,seq,action,stamp FROM study_recent"):
        if term in words:
            words[term].update(processed=seq, action=action, processedAt=stamp)
    for term, hits, last in db.execute("""SELECT e.term,count(*),max(l.stamp) FROM lookup_events l
            JOIN entries e ON e.id=l.entry_id GROUP BY e.term"""):
        get(term).update(hits=hits, last=last)
    for term, note in db.execute("SELECT term,body FROM word_notes"):
        get(term)["note"] = note
    for term, reviews, misses in db.execute("SELECT term,count(*),sum(rating=1) FROM review_logs GROUP BY term"):
        get(term).update(reviews=reviews, misses=misses)
    for term, seen in db.execute("SELECT term,sum(times) FROM encounters GROUP BY term"):
        if term in words:
            words[term]["seen"] = seen
    limits = quotas(db)
    now = int(datetime.now(timezone.utc).timestamp())
    refill = plan_refill(db, words, limits, now, prepare, dictionary)
    daily = db.execute("""SELECT date(stamp),count(*),sum(rating>=3) FROM review_logs
        WHERE stamp>=date('now','localtime','-6 days') GROUP BY 1""").fetchall()
    return dict(words=list(words.values()), limits=limits, refill=refill, queue=queue(db, limits, now), daily=daily,
                due=db.execute("SELECT count(*) FROM study_tracks WHERE due<=?", (now,)).fetchone()[0])


def history(db, term):
    return dict(lookups=db.execute("""SELECT l.stamp,l.surface,e.source FROM lookup_events l
        JOIN entries e ON e.id=l.entry_id WHERE e.term=? ORDER BY l.rowid DESC LIMIT 30""",
        (term,)).fetchall(), reviews=db.execute("""SELECT stamp,skill,rating FROM review_logs
        WHERE term=? ORDER BY rowid DESC LIMIT 30""", (term,)).fetchall(),
        seen=db.execute("""SELECT source,sum(times) FROM encounters WHERE term=?
        GROUP BY source ORDER BY 2 DESC LIMIT 20""", (term,)).fetchall())


def append_note(db, term, text):
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT body FROM word_notes WHERE term=?", (term,)).fetchone()
        body = (old[0] + "\n\n" if old else "") + text
        if len(body)>16000:
            raise ValueError("笔记过长，请先整理后再保存")
        db.execute("INSERT OR REPLACE INTO word_notes VALUES(?,?)", (term,body))
    return True


def dispatch(db, op, req, field, lex=None, dictionary=None):
    if op == 'study':
        prepare = req.get("prepare") is True
        with db:
            db.execute("BEGIN IMMEDIATE" if prepare else "BEGIN")
            return snapshot(db, prepare=prepare, dictionary=dictionary)
    if op == "autofill":
        if type(req.get("enabled")) is not bool:
            raise ValueError("请选择是否自动补词")
        with db:
            db.execute("UPDATE study_limits SET autofill=? WHERE id=1", (req["enabled"],))
        return True
    if op == 'limits':
        fresh, total = req.get('fresh'), req.get('total')
        if type(fresh) != int or type(total) != int or not (0 <= fresh <= total <= 500 and total > 0):
            raise ValueError("每日总量限 1 到 500 张，新卡上限不能超过总量")
        with db:
            db.execute("UPDATE study_limits SET fresh=?,total=? WHERE id=1", (fresh,total))
        return quotas(db)
    if op in ('map_words','page_seen'):
        counts = req.get("counts")
        if not isinstance(counts, dict) or len(counts) > 4000:
            raise ValueError("请分批分析词汇")
        mapping = terms_for(lex, counts)
        if op == 'page_seen':
            levels = tracked(db)
            if req.get("record") is True:
                encounter(db, field(req,"source",200), mapping, counts, levels)
            return {f:levels[t] for f,t in mapping.items() if t in levels}
        return mapping
    if op == 'states':
        terms = req.get('terms')
        if not isinstance(terms,list) or not 1 <= len(terms) <= 1000:
            raise ValueError("每次可设置 1 到 1000 个词")
        with db:
            db.execute("BEGIN IMMEDIATE")
            for t in terms:
                term = field(dict(term=t), "term", 200)
                if req.get("collect") is True and req.get("skill") == "read" and req.get("state") == "new":
                    db.execute("""INSERT INTO entries(term,surface,sentence,source)
                        SELECT ?,?,'','个人词库' WHERE NOT EXISTS(SELECT 1 FROM entries WHERE term=?)""",
                        (term,term,term))
                level(db,term,req.get('skill'),req.get('state'))
        return True
    term = field(req,"term",200)
    if op == 'history':
        return history(db, term)
    if op == 'append_note':
        text = field(req,"body",16000)
        return append_note(db, term, text)
    if op == 'note':
        body = field(req,"body",16000,optional=True)
        with db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT body FROM word_notes WHERE term=?", (term,)).fetchone()
            if "previous" in req and req["previous"] != (old[0] if old else ""):
                raise ValueError("笔记已更新，请重新打开词条并核对，草稿仍在本窗口")
            if body:
                db.execute("INSERT OR REPLACE INTO word_notes VALUES(?,?)", (term,body))
            else:
                db.execute("DELETE FROM word_notes WHERE term=?", (term,))
        return True
    if op == 'grade':
        return grade(db, term, req.get('skill'), req.get('rev'), req.get('rating'))
    raise ValueError("未知请求")
