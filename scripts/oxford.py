"""Read-only interface to the optional local Oxford index; no MDX dependencies at runtime."""
from pathlib import Path
import json
import sqlite3
import zlib

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "data/dictionaries/oxford.sqlite"
ECDICT = ROOT / ".runtime/ecdict.sqlite"
SOURCES = (("oald9", "牛津高阶 · 英汉"), ("student", "牛津学生 · 英英"))
ABBREV = {"noun":"n.", "verb":"v.", "adjective":"adj.", "adverb":"adv.",
          "pronoun":"pron.", "preposition":"prep.", "conjunction":"conj.",
          "determiner":"det.", "phrasal verb":"短语动词", "idiom":"习语",
          "modal verb":"情态动词", "auxiliary verb":"助动词", "exclamation":"感叹词"}


def index_for(ecdict):
    return INDEX if ecdict.resolve() == ECDICT else ecdict.parent/"oxford.sqlite"


def short_meaning(doc):
    lines = []
    for s in doc["senses"]:
        pos = ABBREV.get(s["pos"],s["pos"])
        line = (pos+" "+(s["zh"] or s["en"])).strip()
        if line and line not in lines:
            lines.append(line)
        if len(lines) >= 4:
            break
    return "\n".join(lines)


def open_index(path):
    if not path.is_file():
        return None
    conn = None
    try:
        conn = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)
        if conn.execute("PRAGMA user_version").fetchone()[0] == 1:
            return conn
    except sqlite3.Error:
        pass
    if conn is not None:
        conn.close()
    return None


def article(db, term, source):
    senses, pictures, ipa = [], [], ""
    seen = set()
    for data, in db.execute("SELECT data FROM articles WHERE term=? AND source=?", (term,source)):
        doc = json.loads(zlib.decompress(data))
        ipa = ipa or doc["phonetic"]
        pictures.extend(doc["pictures"])
        for s in doc["senses"]:
            ident = (s["pos"], s["zh"], s["en"], s["usage"])
            if ident not in seen:
                senses.append(s)
                seen.add(ident)
    if not senses:
        return None
    if term == "i":
        senses.sort(key=lambda s: s["pos"]!="pronoun")
    return dict(head=term, phonetic=ipa, senses=senses, pictures=list(dict.fromkeys(pictures)))


def lookup(db, word, lemma, has_fallback):
    if not db:
        return [], {}, ""
    forms = list(dict.fromkeys((word,lemma)))
    if word in ("am","is","are","was","were","been","being"):
        forms = ["be"]
    results = []
    for code, label in SOURCES:
        docs = []
        for form in forms:
            doc = article(db,form,code)
            if doc:
                docs.append(doc)
        # Some redirects point to a related word rather than a true inflection.
        # Never silently replace a known ECDICT definition with those.
        if not docs and not has_fallback:
            redirect = db.execute("SELECT target FROM aliases WHERE term=? AND source=?",
                                  (word,code)).fetchone()
            if redirect and not redirect[0].endswith("-"):
                ref = article(db,redirect[0],code)
                if ref:
                    docs.append(ref)
        if docs:
            results.append(dict(code=code,label=label,articles=docs))
    voices = dict(db.execute("SELECT accent,name FROM voices WHERE term=?", (word,)))
    pronunciation = db.execute("SELECT ipa FROM pronunciations WHERE term=?", (word,)).fetchone()
    return results, voices, pronunciation[0] if pronunciation else ""


def media(db, name):
    if not db or not isinstance(name,str) or not name.endswith((".jpg",".mp3")):
        return None
    row = db.execute("SELECT data FROM files WHERE name=?", (name,)).fetchone()
    return row[0] if row else None
