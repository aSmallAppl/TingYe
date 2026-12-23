"""One-time import of the two user-supplied Oxford dictionaries. Runtime uses SQLite only."""
import argparse
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".runtime/dict-build"))
from lxml import html
from mdict_utils.reader import MDX, MDD

DEST = ROOT / "data/dictionaries/oxford.sqlite"
SPACE = re.compile(r"\s+")
MUSIC = re.compile(r"_([gu][bs])_\d+\.mp3$", re.I)


def text(node):
    return SPACE.sub(" ", node.text_content().replace("\u200b", "")).strip() if node is not None else ""


def pair(node):
    """Only return visible text, never markup, external links or book scripts."""
    if node is None:
        return "", ""
    translations = []
    for cn in list(node.iter("chn")):
        translations.append(text(cn))
        cn.drop_tree()
    return text(node), " ".join(translations)


def normalize(s):
    return SPACE.sub(" ", s.strip("\ufeff").strip()).casefold().replace("’", "'").replace("‐", "-").replace("‑", "-")


def decode_entry(raw, source, voices, pronunciations):
    root = html.fromstring(raw)
    bilingual = source == "oald9"
    senses = []
    pictures = []
    ipa = ""
    for tag in list(root.iter("script", "style")):
        tag.drop_tree()
    for link in root.iter("a"):
        href = link.get("href", "")
        if not href.startswith("sound://audio/"):
            continue
        audio = href.split("/")[-1].lower()
        wd = link.getparent().get("wd")
        accent = MUSIC.search(audio)
        if accent and wd:
            voices.setdefault((normalize(wd), accent[1]), audio)
    if bilingual:
        for group in root.iter("pron", "pron-gs"):
            surface = group.get("wd")
            sound = text(group.find(".//phon"))
            if surface and sound:
                pronunciations.setdefault(normalize(surface), sound)
        for img in root.iter("img", "xhtml:img"):
            src = img.get("src", "").lower()
            if src.endswith(".jpg") and src not in pictures:
                pictures.append(src)
        for phon in root.iter("phon"):
            if not any(p.tag in ("vp-g", "dr-g", "idm-g", "pv-g") for p in phon.iterancestors()):
                ipa = text(phon)
                break
    # Subentries like a phrasal verb may have their own MDX entry. Keep those
    # standalone senses but don't mislabel them as definitions of the headword.
    for definition in root.iter("def" if bilingual else "d"):
        parents = list(definition.iterancestors())
        tags = [p.tag for p in parents]
        if "dr-g" in tags or "defs" in tags or "def" in tags:
            continue
        if any(n in tags for n in ("idm-g","pv-g","id-g")) and any(n in tags for n in ("subentry-g","h-g","entry")):
            continue
        container = next((p for p in parents if p.tag in ("sn-g","n-g","n0-g")), None)
        if container is None:
            continue
        group = next((p for p in parents if p.tag in ("subentry-g","h-g","idm-g","pv-g","id-g")), None)
        pos = ""
        if group is not None:
            if group.tag in ("idm-g","id-g"):
                pos = "idiom"
            elif group.tag == "pv-g":
                pos = "phrasal verb"
            else:
                pos = text(group.find("top-g//pos-blk/pos" if bilingual else "hwd-g/z_p"))
        en, zh = pair(definition)
        if not (en or zh):
            continue
        usage = text(container.find("cf-blk/cf" if bilingual else "cf"))
        examples = []
        for x in container.iter("x"):
            if len(examples) == 4:
                break
            owner = next((p for p in x.iterancestors() if p.tag in ("sn-g","n-g","n0-g")), None)
            if owner is container:
                ex = pair(x)
                if ex[0] and ex not in examples:
                    examples.append(ex)
        sense = dict(pos=pos, zh=zh, en=en, usage=usage, examples=examples)
        if sense not in senses:
            senses.append(sense)
    if not senses:
        return None
    return dict(phonetic=ipa, senses=senses, pictures=pictures)


def load_entries(db, path, source, voices, pronunciations):
    count = aliases = 0
    for raw_key, value in MDX(str(path)).items():
        term = normalize(raw_key.decode("utf-8"))
        raw = value.decode("utf-8").rstrip("\x00").strip()
        if not term or not raw:
            continue
        if raw.startswith("@@@LINK="):
            target = normalize(raw[8:])
            if target and term != target:
                db.execute("INSERT OR IGNORE INTO aliases VALUES(?,?,?)", (term, source, target))
                aliases += 1
            continue
        doc = decode_entry(raw, source, voices, pronunciations)
        if doc:
            data = zlib.compress(json.dumps(doc,ensure_ascii=False,separators=(",",":")).encode(), 3)
            db.execute("INSERT INTO articles VALUES(?,?,?)", (term, source, data))
            count += 1
    print(source, count, "articles,", aliases, "redirects", flush=True)
    if count < (40000 if source=="oald9" else 18000):
        raise ValueError("Unexpected dictionary structure")


def load_media(db, path, extension):
    count = 0
    for name, data in MDD(str(path)).items():
        name = name.decode("utf-8").replace("\\", "/").split("/")[-1].lower()
        if not name.endswith(extension):
            continue
        if extension == ".jpg" and not data.startswith(b"\xff\xd8"):
            continue
        db.execute("INSERT OR IGNORE INTO files VALUES(?,?)", (name, data))
        count += 1
    print(extension, count, "media files", flush=True)


def build(folder, dest=DEST):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as scratch:
        tmp = Path(scratch) / "index.sqlite"
        db = sqlite3.connect(tmp)
        try:
            db.executescript("""
                PRAGMA journal_mode=OFF;
                PRAGMA synchronous=OFF;
                PRAGMA cache_size=-48000;
                PRAGMA user_version=1;
                CREATE TABLE articles(term TEXT,source TEXT,data BLOB);
                CREATE TABLE aliases(term TEXT,source TEXT,target TEXT,PRIMARY KEY(term,source)) WITHOUT ROWID;
                CREATE TABLE pronunciations(term TEXT PRIMARY KEY, ipa TEXT) WITHOUT ROWID;
                CREATE TABLE voices(term TEXT,accent TEXT,name TEXT,PRIMARY KEY(term,accent)) WITHOUT ROWID;
                CREATE TABLE files(name TEXT UNIQUE,data BLOB);
            """)
            voices, pronunciations = {}, {}
            for src in ("oald9","student"):
                load_entries(db, folder / (src+".mdx"), src, voices, pronunciations)
            db.executemany("INSERT INTO pronunciations VALUES(?,?)", pronunciations.items())
            db.execute("CREATE INDEX terms ON articles(term,source)")
            load_media(db, folder/"student.mdd", ".mp3")
            load_media(db, folder/"oald9.mdd", ".jpg")
            db.executemany("INSERT INTO voices SELECT ?,?,name FROM files WHERE name=?",
                           ((k,a,n) for (k,a),n in voices.items() if k))
            print("Audio links:", db.execute("SELECT count(*) FROM voices").fetchone()[0])
            db.commit()
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Oxford import failed verification")
        finally:
            db.close()
        tmp.replace(dest)
    print("Ready:", dest)


def unpack(archive, folder, source):
    with ZipFile(archive) as z:
        for ext in (".mdx",".mdd"):
            item, = (x for x in z.infolist() if x.filename.lower().endswith(ext))
            if item.file_size > 1024**3:
                raise ValueError("Unexpected archive size")
            with z.open(item) as src, (folder/(source+ext)).open("xb") as out:
                shutil.copyfileobj(src, out, 1024**2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bilingual_zip", type=Path)
    parser.add_argument("student_zip", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(dir=ROOT/".runtime") as folder:
        unpack(args.bilingual_zip, Path(folder), "oald9")
        unpack(args.student_zip, Path(folder), "student")
        build(Path(folder))
