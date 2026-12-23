"""One UTF-8 JSON request via stdin. No HTTP listener, paths or keys in web content."""
import base64
import json
from pathlib import Path
import re
import sqlite3
import sys
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from learning import Book, Lexicon, auto_collect, clean, explain
import oxford
import frequency
import study_store
from api_profile import load_profile
import task_models


def field(req, name, limit, optional=False):
    value = req.get(name, "")
    if not isinstance(value, str) or len(value) > limit or (not optional and not value.strip()):
        raise ValueError("请检查选区或输入长度")
    return value.strip()


def dispatch(req, folder=ROOT / "data", dictionary=ROOT / ".runtime/ecdict.sqlite"):
    op = req["op"]
    profile = folder / "explanation.dpapi"
    if op == "sense_batch":
        from sense_router import scan
        with closing(Lexicon(dictionary)) as lex:
            return scan(folder, lex, req.get("pairs"))
    if op in ("sense","sense_confirm"):
        from sense_router import Context, choose, confirm
        word = clean(field(req, "word", 120))
        sentence = field(req, "sentence", 1600)
        with closing(Lexicon(dictionary)) as lex:
            ctx = Context(lex.describe(word), word, sentence)
        if op == "sense_confirm":
            return confirm(folder, ctx, field(req,"key",64), req.get("pick"))
        return choose(folder, ctx, req.get("mode","local"), game=req.get("game") is True)
    if op == "frequency":
        return frequency.checklist(dictionary, field(req, "group", 12))
    if op == "info":
        return dict(dictionary=dictionary.exists() or oxford.index_for(dictionary).exists(), ai=profile.exists(),
                    vision=(folder / "vision.dpapi").exists(), chatModels=task_models.chat_options(folder))
    if op == "dictionary_media":
        with closing(Lexicon(dictionary)) as lex:
            media = oxford.media(lex.oxford, field(req, "name", 240))
            if not media:
                raise ValueError("词典资源未找到")
            return base64.b64encode(media).decode("ascii")
    if op == "ask":
        image = req.get("image")
        if image is not None:
            prefix = "data:image/jpeg;base64,"
            if not isinstance(image, str) or len(image) > 2600000 or not image.startswith(prefix):
                raise ValueError("请重新框选较小的图片")
            try:
                data = base64.b64decode(image[len(prefix):], validate=True)
                if not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
                    raise ValueError()
            except ValueError:
                raise ValueError("截图无效，请重新框选") from None
            if (folder / "vision.dpapi").exists():
                profile = folder / "vision.dpapi"
        try:
            config = load_profile(profile)
        except Exception:
            if image:
                raise ValueError("请在「设置 → 分任务模型」配置支持图片输入的模型") from None
            raise ValueError("请先在「设置 → 分任务模型」配置并保存 API") from None
        config = task_models.select(config, task_models.load_tasks(folder),
                                    "image" if image else "text", req.get("chatModel", ""))
        question = field(req, "question", 600)
        quote = field(req, "quote", 2400)
        context = field(req, "context", 4200)
        history = [(field(x, "question", 600), field(x, "quote", 2400) if "quote" in x else quote,
                    field(x, "answer", 3200))
                   for x in req.get("history", [])[-2:]]
        try:
            return explain(*config, context, quote, question, history, reading=True, image=image)
        except Exception:
            if image:
                raise ValueError("图片讲解失败，请检查网络和「设置 → 分任务模型」中的图片问答模型") from None
            raise ValueError("讲解请求失败，请检查网络和问答 API 设置") from None

    if op in ("lookup", "lookup_save", "save", "query_word"):
        surface = clean(field(req, "word", 120))
        if not surface:
            raise ValueError("请选择英文单词或短语")
        with closing(Lexicon(dictionary)) as lex:
            item = lex.describe(surface)
        ids = req.get("historyIds")
        if op=="lookup" and ids and (folder/"senses.sqlite").exists():
            if not isinstance(ids,list) or len(ids)>150 or any(type(x) is not int for x in ids):
                raise ValueError("例句编号无效")
            from sense_router import Context, cache, cached
            item["historySenses"] = {}
            with closing(Book(folder).db) as history, cache(folder) as db, closing(Lexicon(dictionary)) as lex:
                sql = "SELECT id,surface,sentence FROM entries WHERE term=? AND id IN (" + ",".join("?"*len(ids)) + ")"
                for eid,form,text in history.execute(sql,(item["term"],*ids)):
                    if text:
                        try:
                            ctx = Context(item if form==surface else lex.describe(form), form, text)
                        except ValueError:
                            continue
                        result = cached(db,ctx)
                        if result:
                            item["historySenses"][eid] = result
        if op == "lookup" or (op == "lookup_save" and not auto_collect(surface, item)):
            return item
        if op == "query_word" and not auto_collect(surface, item):
            raise ValueError("未找到这个短语，请缩小选区")
        term = item["term"]
        if op == "save":
            item = {k: item[k] for k in ("term", "phonetic", "meaning")}

    book = Book(folder)
    with closing(book.db) as db:
        if op=="read_state":
            return study_store.read_state(db, field(req,"term",200))
        if op in ("study","autofill","history","limits","note","append_note","states","grade"):
            return study_store.dispatch(db, op, req, field, dictionary=dictionary)
        if op in ("page_seen", "map_words"):
            with closing(Lexicon(dictionary)) as lex:
                return study_store.dispatch(db, op, req, field, lex)
        if op == "query_word":
            book.save(term, surface, "", "手动查词", queried=True)
            return item
        if op == "audio":
            clip = book.audio(int(req["id"]))
            if not clip:
                raise ValueError("这条例句没有原声")
            return base64.b64encode(clip).decode("ascii")
        if op in ("save", "lookup_save"):
            title = field(req, "title", 180)
            doc = field(req, "doc", 64)
            cfi = field(req, "cfi", 4096)
            if not re.fullmatch("[a-f0-9]{64}", doc) or not (
                    cfi.startswith("epubcfi(") or re.fullmatch(r"pdf:[1-9]\d{0,6}:\d{1,9}:\d{1,9}", cfi)):
                raise ValueError("原文位置无效")
            sentence = field(req, "sentence", 1600)
            source = "阅读 · " + title + " · " + field(req, "chapter", 120)
            # A single legacy entry can point at several positions in the same book.
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS reader_places(
                    entry_id INTEGER, doc TEXT, cfi TEXT, PRIMARY KEY(entry_id, doc, cfi))""")
                db.execute("""CREATE TRIGGER IF NOT EXISTS reader_cleanup AFTER DELETE ON entries
                    BEGIN DELETE FROM reader_places WHERE entry_id=old.id; END""")
                db.execute("""INSERT OR IGNORE INTO entries(term,surface,sentence,source)
                              VALUES(?,?,?,?)""", (term, surface, sentence, source))
                rowid = book.find(term, sentence, source)[0]
                db.execute("INSERT OR IGNORE INTO reader_places VALUES(?,?,?)", (rowid, doc, cfi))
                if op == "lookup_save":
                    study_store.lookup(db, rowid, surface, cfi)
                else:
                    study_store.restore_word(db, term)
                item["readState"] = study_store.read_state(db,term)
            if op=="lookup_save" and (folder/"senses.sqlite").exists():
                from sense_router import Context, choose
                try:
                    item["previousSense"] = choose(folder,Context(item,surface,sentence),"cached")
                except (ValueError, sqlite3.Error):
                    pass
            return dict(id=rowid, **item)
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if op == "list":
            places = {}
            if "reader_places" in tables:
                for i, doc, cfi in db.execute("SELECT entry_id,doc,cfi FROM reader_places"):
                    places.setdefault(i, []).append(dict(doc=doc, cfi=cfi))
            audio = {r[0] for r in db.execute("SELECT entry_id FROM entry_audio")}
            states = study_store.tracked(db)
            return [dict(id=i, term=t, surface=s, sentence=line, source=src, created=stamp,
                         audio=i in audio, places=places.get(i, []), level=states.get(t, "new"))
                    for i, t, s, line, src, stamp in book.entries()]
        if op == "level":
            term = field(req, "term", 120)
            level = field(req, "level", 16)
            if level not in ("learning", "known") or not db.execute(
                    "SELECT 1 FROM entries WHERE term=?", (term,)).fetchone():
                raise ValueError("未找到这个收藏词")
            with db:
                study_store.level(db, term, "read", level)
            return level
        if op == "unsave":
            # Older clients still send the selected location. Validate it, then retire the term.
            if "reader_places" not in tables:
                return False
            i, doc, cfi = int(req["id"]), field(req,"doc",64), field(req,"cfi",4096)
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("""SELECT term FROM entries JOIN reader_places ON entries.id=entry_id
                                    WHERE entry_id=? AND doc=? AND cfi=?""", (i,doc,cfi)).fetchone()
                if not row:
                    return False
                study_store.level(db,row[0],"read","known")
                return True
    raise ValueError("未知请求")


def respond(req):
    try:
        return {"value": dispatch(req)}
    except ValueError as e:
        return {"error": str(e)}
    except sqlite3.Error:
        return {"error": "词库暂不可用，请稍后再试"}
    except Exception:
        return {"error": "无法处理本次请求"}


if __name__ == "__main__":
    print(json.dumps(respond(json.loads(sys.stdin.buffer.read(3 * 1024 * 1024)))))
