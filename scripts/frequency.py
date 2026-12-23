"""Build a separate, optional frequency index from the project's pinned ECDICT."""
from contextlib import closing
import csv
from pathlib import Path
import re
import sqlite3
import tempfile


BE_FORMS = {"am", "is", "are", "was", "were", "been", "being"}


def build(src):
    dest = src.with_name("frequency.sqlite")
    items = {}
    aliases = set()
    with src.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            word = row["word"].strip().casefold()
            form = re.search(r"(?:^|/)0:([^/]+)", row["exchange"])
            term = form[1].strip().casefold() if form else word
            if word != term:
                aliases.add(word)
            if not (row["bnc"] or row["frq"] or row["oxford"]):
                continue
            if term in BE_FORMS:
                term = "be"
            if not re.fullmatch(r"[a-z]+(?:['-][a-z]+)*", term):
                continue
            stats = items.setdefault(term, [None, None, 0])
            for i, k in enumerate(("bnc", "frq")):
                v = row[k]
                if v.isdigit() and 0 < int(v) < (stats[i] or 10**9):
                    stats[i] = int(v)
            stats[2] |= int(row["oxford"] == "1")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        path = Path(tmp) / dest.name
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE ranks(term TEXT PRIMARY KEY, bnc INTEGER,
                          frq INTEGER, oxford INTEGER) WITHOUT ROWID""")
            db.executemany("INSERT INTO ranks VALUES (?,?,?,?)",
                           ((k, *v) for k,v in items.items() if any(v) and k not in aliases))
        path.replace(dest)


def open_ranks(dictionary):
    path = dictionary.with_name("frequency.sqlite")
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True) if path.is_file() else None


def label(db, term, surface=""):
    if db is None:
        return ""
    if surface in BE_FORMS:
        term = "be"
    row = db.execute("SELECT bnc,frq,oxford FROM ranks WHERE term=?", (term,)).fetchone()
    if not row:
        return ""
    bnc, frq, oxford = row
    head = term if surface and term != surface else ""
    return " · ".join(x for x in (head, f"BNC #{bnc}" if bnc else "", f"FRQ #{frq}" if frq else "",
                                   "牛津核心" if oxford else "") if x)


def checklist(dictionary, group):
    db = open_ranks(dictionary)
    if db is None:
        raise ValueError("尚未建立词频索引，请运行 scripts/frequency.py")
    with closing(db):
        if group == "oxford":
            return db.execute("""SELECT term,NULL FROM ranks WHERE oxford=1
                                 ORDER BY bnc IS NULL,bnc,term""").fetchall()
        if group not in ("bnc", "frq"):
            raise ValueError("未知词频表")
        return db.execute(f"""SELECT term,{group} FROM ranks WHERE {group} BETWEEN 1 AND 10000
                             ORDER BY {group},term""").fetchall()


if __name__ == "__main__":
    build(Path(__file__).resolve().parents[1] / ".runtime/ecdict.csv")
