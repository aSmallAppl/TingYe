"""Build a local, read-only ECDICT index. Keep the upstream license alongside it."""
import csv
import frequency
import sqlite3
from fetch import ROOT, download

BASE = "https://raw.githubusercontent.com/skywind3000/ECDICT/39cfb9672c0906b63569e0453c2e6abfb9ab182a/"


def main():
    db = ROOT / "ecdict.sqlite"
    ready = db.exists() and (ROOT / "ECDICT-LICENSE.txt").exists()
    if ready and (ROOT / "frequency.sqlite").exists():
        return
    download(BASE + "LICENSE", ROOT / "ECDICT-LICENSE.txt", 1063,
             "git:594da8a1009c6a9b96d0fe8d1689aa192cf187fe", 1)
    src = ROOT / "ecdict.csv"
    download(BASE + src.name, src, 66009548, "git:0e527e22e0e0d22f012b0ed251a8dddd5891773b", 8)
    frequency.build(src)
    if ready:
        return
    tmp = db.with_suffix(".building")
    con = sqlite3.connect(tmp)
    try:
        con.executescript("""
            DROP TABLE IF EXISTS words;
            CREATE TABLE words(term TEXT PRIMARY KEY, ipa TEXT, meaning TEXT, forms TEXT) WITHOUT ROWID;
        """)
        with src.open(encoding="utf-8-sig", newline="") as f:
            con.executemany("INSERT OR IGNORE INTO words VALUES (?,?,?,?)", (
                (row["word"].strip().casefold(), row["phonetic"],
                 (row["translation"] or row["definition"]).replace(r"\n", "\n"), row["exchange"])
                for row in csv.DictReader(f) if row["word"].strip()))
        n = con.execute("SELECT COUNT(*) FROM words").fetchone()[0]
        if n < 500000:
            raise ValueError("Incomplete ECDICT index")
        con.commit()
    finally:
        con.close()
    tmp.replace(db)
    print(f"ECDICT: {n} entries")


if __name__ == "__main__":
    main()
