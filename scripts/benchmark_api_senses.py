"""Opt-in benchmark for the configured DeepSeek Flash endpoint. No learner data."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

# Also support python -I -S without loading user packages or startup extensions.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from api_profile import load_profile
from learning import NoRedirect
import oxford
from sense_cases import cases

ROOT = Path(__file__).resolve().parents[1]



from sense_router import messages


def prepare(row, *, game_context=False):
    word, sentence, gold, senses, group = row
    if not all(s["en"] for s in senses):
        raise ValueError("Missing English gloss")
    payload = dict(model="deepseek-flash", messages=messages(word, sentence, senses, game_context),
                   thinking={"type":"disabled"}, temperature=0, max_tokens=8, stream=False)
    data = json.dumps(payload, ensure_ascii=False).encode("utf8")
    if len(data) > 6000:
        raise ValueError("Oversize item")
    return data, dict(id=hashlib.sha256(data).hexdigest(),word=word,gold=gold,
                      bucket=group,n=len(senses))


def request(config, job):
    endpoint, model, key = config
    url = urlsplit(endpoint)
    if (url.scheme != "https" or url.hostname != "api.deepseek.com" or url.port not in (None,443)
            or url.path not in ("/chat/completions","/v1/chat/completions")
            or model != "deepseek-flash" or not key):
        raise ValueError("Expected configured DeepSeek Flash service")
    data, meta = job
    req = urllib.request.Request(endpoint,data=data,headers={"Content-Type":"application/json",
                                 "Authorization":"Bearer "+key})
    opener = urllib.request.build_opener(NoRedirect())
    start = time.perf_counter()
    with opener.open(req,timeout=20) as response:
        result = json.loads(response.read(65536))
    latency = round(1000*(time.perf_counter()-start),1)
    choice = result["choices"][0]
    answer = (choice["message"]["content"] or "").strip()
    usage = result["usage"]
    pick = int(answer) if re.fullmatch(r"[0-9]{1,2}",answer) else -1
    if pick>meta["n"] or choice["finish_reason"]!="stop":
        pick = -1
    return dict(meta,pick=pick,ms=latency,model=result["model"],
                prompt=usage["prompt_tokens"],completion=usage["completion_tokens"],
                hit=usage.get("prompt_cache_hit_tokens",0))


def stats(rows):
    if not rows:
        return
    prompt,completion,hit = (sum(x[k] for x in rows) for k in ("prompt","completion","hit"))
    times = sorted(x["ms"] for x in rows)
    print(dict(n=len(rows),correct=sum(x["gold"]==x["pick"] for x in rows),
               invalid=sum(x["pick"]==-1 for x in rows),prompt=prompt,completion=completion,hit=hit,
               median_ms=statistics.median(times),p95_ms=times[(95*len(rows)-1)//100]))
    for group in sorted({x["bucket"] for x in rows}):
        subset = [x for x in rows if x["bucket"]==group]
        print(group,len(subset),[(x["word"],x["gold"],x["pick"]) for x in subset if x["pick"]!=x["gold"]])


def restrict_requests(endpoint):
    """Restrict the benchmark process to the approved HTTPS destination."""
    def audit(event, args):
        if event == "urllib.Request" and args[0] != endpoint:
            raise PermissionError("Unexpected request")
        if event == "http.client.send":
            connection = args[0]
            host = getattr(connection, "_tunnel_host", None) or connection.host
            if host != "api.deepseek.com":
                raise PermissionError("Unexpected HTTP destination")
        if event in ("subprocess.Popen", "os.system", "os.startfile"):
            raise PermissionError("No helper processes allowed")
    sys.addaudithook(audit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--send",action="store_true",help="Send synthetic questions to the configured paid API")
    parser.add_argument("--limit",type=int,choices=range(1,37),default=36)
    parser.add_argument("--game-context",action="store_true",help="Use a game source hint on the 12 game items")
    args = parser.parse_args()
    out = ROOT / ".runtime" / ("wsd-api-game.jsonl" if args.game_context else "wsd-api-flash.jsonl")
    with closing(oxford.open_index(oxford.INDEX)) as db:
        rows = cases(db)
        if args.game_context:
            rows = [r for r in rows if r[4]=="game" or r[0] in ("tank","boss")]
        jobs = [prepare(row, game_context=args.game_context) for row in rows[:args.limit]]
    saved = {}
    if out.exists():
        saved = {x["id"]:x for x in map(json.loads,out.read_text("utf8").splitlines())}
    pending = [j for j in jobs if j[1]["id"] not in saved]
    if args.send and pending:
        config = load_profile(ROOT/"data/explanation.dpapi")
        restrict_requests(config[0])
        with out.open("a",encoding="utf8") as log, ThreadPoolExecutor(max_workers=3) as pool:
            def record(row):
                print(json.dumps(row),file=log,flush=True)
                saved[row["id"]] = row
                print(len(saved),row["word"],row["pick"],row["ms"],row["prompt"],row["completion"],flush=True)
            if not saved:
                record(request(config,pending.pop(0)))
            for i in range(0,len(pending),3):
                group = [pool.submit(request,config,job) for job in pending[i:i+3]]
                failed = None
                for future in group:
                    if future.exception() is None:
                        record(future.result())
                    else:
                        failed = future.exception()
                if failed is not None:
                    raise failed
    stats([dict(saved[m["id"]],gold=m["gold"]) for _,m in jobs if m["id"] in saved])


if __name__=="__main__":
    try:
        main()
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code}, stopped")
    except urllib.error.URLError as e:
        sys.exit(f"Network failure: {type(e.reason).__name__}, stopped")
    except Exception as e:
        sys.exit(f"{type(e).__name__}, stopped")
