"""Reproducible, read-only local sense benchmark. No vocabulary records or API calls."""
import argparse
from contextlib import closing
import json
from math import ceil
import random
import re
import statistics
import ctypes as ct
import time

import oxford
from sense_engine import worker,RUNTIME

BINS = [(2,4),(5,9),(10,48)]


def samples(db, n):
    # Unique headwords. Only a single English example is sent, never its translation,
    # label or the examples associated with candidate definitions.
    rng = random.Random(1219)
    words = [t for t, in db.execute("""SELECT DISTINCT term FROM articles WHERE source='oald9'
        AND length(term) BETWEEN 2 AND 18 AND term NOT GLOB '*[^a-z]*' ORDER BY term""")]
    rng.shuffle(words)
    groups = [[] for _ in BINS]
    for word in words:
        if min(map(len,groups)) >= n:
            break
        article = oxford.article(db,word,"oald9")
        if not article:
            continue
        senses=article['senses']
        group=next((i for i,(lo,hi) in enumerate(BINS) if lo<=len(senses)<=hi),None)
        if group is None or len(groups[group])>=n or any(not s['en'] for s in senses):
            continue
        pattern = re.compile(r"\b"+re.escape(word)+r"\b",re.I)
        by_sense = []
        for index,sense in enumerate(senses,1):
            examples=[]
            for en,_ in sense['examples']:
                if (len(pattern.findall(en))==1 and 6<=len(en.split())<=35 and
                        not re.search(r"[()=/\[\]]",en) and en[-1:] in ['.','?','!']):
                    examples.append(pattern.sub(r"[\g<0>]",en))
            if examples:
                by_sense.append((index,examples))
        if len(by_sense)<2:
            continue
        gold, choices = rng.choice(by_sense)
        groups[group].append((word,rng.choice(choices),gold,senses,str(group)))
    rows = sum(groups,[])
    rng.shuffle(rows)
    print("Samples",list(map(len,groups)),"first-sense baseline",sum(x[2]==1 for x in rows),len(rows),flush=True)
    return rows


def gpu():
    """Read the device counter directly through NVIDIA's local driver. No monitoring tools."""
    class Memory(ct.Structure):
        _fields_ = [(k,ct.c_uint64) for k in ("total","free","used")]
    try:
        nvml=ct.WinDLL("nvml.dll")
        if nvml.nvmlInit_v2():
            return 0
        try:
            handle=ct.c_void_p()
            info=Memory()
            if not nvml.nvmlDeviceGetHandleByIndex_v2(0,ct.byref(handle)):
                if not nvml.nvmlDeviceGetMemoryInfo(handle,ct.byref(info)):
                    return info.used//1048576
        finally:
            nvml.nvmlShutdown()
    except (AttributeError,OSError):
        pass
    return 0


def report(out):
    times=sorted(row['ms'] for row in out)
    return dict(total=len(out),correct=sum(x["gold"]==x["pick"] for x in out),
        abstained=sum(x["pick"]==0 for x in out),errors=sum(x["pick"]<0 for x in out),
        median_ms=round(statistics.median(times),1),p95_ms=round(times[ceil(.95*len(out))-1],1))


def bench(model, rows, cpu, name):
    base = gpu()
    start = time.perf_counter()
    out=[]
    path=RUNTIME/f"wsd-{name}-{model}{'-cpu' if cpu else ''}.json"
    with worker(model,cpu) as c, path.with_suffix(".jsonl").open("w",encoding="utf8") as journal:
        cold=round(time.perf_counter()-start,2)
        c.choose(model,rows[0][1],rows[0][0],rows[0][3])
        memory=[gpu()]
        for i,(word,text,gold,senses,bucket) in enumerate(rows):
            t=time.perf_counter()
            try:
                pick,score=c.choose(model,text,word,senses)
            except (OSError,RuntimeError,ValueError) as e:
                print(word,str(e)[:120],flush=True)
                pick,score=-1,None
                if len(out)>3 and all(x["pick"]==-1 for x in out[-3:]):
                    raise
            out.append(dict(word=word,gold=gold,pick=pick,score=score,bucket=bucket,n=len(senses),
                            ms=round(1000*(time.perf_counter()-t),1)))
            print(json.dumps(out[-1]),file=journal,flush=True)
            if (i+1)%50==0:
                memory.append(gpu())
                print(model,i+1,report(out),flush=True)
        memory.append(gpu())
    stats=dict(model=model,cpu=cpu,ready_s=cold,device_baseline_MiB=base,
               device_delta_MiB=statistics.median(memory)-base,measurements=memory,
               overall=report(out),groups={b:report([x for x in out if x['bucket']==b])
               for b in sorted(set(x["bucket"] for x in out))})
    path=RUNTIME/f"wsd-{name}-{model}{'-cpu' if cpu else ''}.json"
    path.write_text(json.dumps(dict(summary=stats,rows=out),indent=2),"utf8")
    print(stats,flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--models",nargs="+",default=["2b","4b","reranker","1.5b"])
    parser.add_argument("--per-group",type=int,default=100)
    parser.add_argument("--cpu",action="store_true")
    parser.add_argument("--cases",action="store_true")
    args=parser.parse_args()
    with closing(oxford.open_index(oxford.INDEX)) as db:
        if args.cases:
            from sense_cases import cases
            rows = cases(db)
        else:
            rows=samples(db,args.per_group)
    for m in args.models:
        bench(m,rows,args.cpu,"cases" if args.cases else str(args.per_group))

if __name__=="__main__":
    main()
