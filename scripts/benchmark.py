"""Repeat full clip transcription in a fresh process per model."""
import argparse
import json
import threading
from time import perf_counter

from engine import ROOT, RATE, audio, load, np, recognize


def main():
    p = argparse.ArgumentParser()
    p.add_argument("model", choices=["base.en", "small.en"])
    p.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    p.add_argument("--repeat", type=int, default=10)
    p.add_argument("--file", help="Use one custom audio file instead of the test set")
    args = p.parse_args()
    if args.repeat < 1:
        p.error("--repeat must be positive")
    files = [args.file] if args.file else ["lead.wav", "polite.wav", "candle.wav", "jfk.flac"]
    clips = [(f, audio(f if args.file else ROOT / "samples" / f)) for f in files]
    result = {"model": args.model, "device": args.device, "repeats": args.repeat, "clips": []}
    stopped = threading.Event()
    used = []
    if args.device == "cuda":
        import pynvml as nv
        nv.nvmlInit()
        handle = nv.nvmlDeviceGetHandleByIndex(0)
        result["gpu"] = nv.nvmlDeviceGetName(handle)

        def monitor():
            while True:
                used.append(nv.nvmlDeviceGetMemoryInfo(handle).used / 2**20)
                if stopped.wait(0.025):
                    return

        thread = threading.Thread(target=monitor, daemon=True)
        thread.start()
    start = perf_counter()
    model = load(args.model, args.device)
    result["load_ms"] = round((perf_counter() - start) * 1000, 1)
    result["precision"] = model.model.compute_type
    start = perf_counter()
    recognize(model, clips[0][1])
    result["warmup_ms"] = round((perf_counter() - start) * 1000, 1)
    for filename, samples in clips:
        times, texts = [], []
        for _ in range(args.repeat):
            start = perf_counter()
            text = recognize(model, samples)
            times.append(round(1000 * (perf_counter() - start), 2))
            if text not in texts:
                texts.append(text)
        entry = dict(file=filename, seconds=round(len(samples) / RATE, 3), texts=texts,
                     p50_ms=round(float(np.median(times)), 1),
                     p95_ms=round(float(np.percentile(times, 95)), 1), times_ms=times)
        result["clips"].append(entry)
        print(filename, entry["seconds"], "s", entry["p50_ms"], "ms (median)", texts, flush=True)
    if args.device == "cuda":
        stopped.set()
        thread.join()
        nv.nvmlShutdown()
        result.update(start_mib=round(used[0]), peak_mib=round(max(used)),
                      peak_delta_mib=round(max(used) - used[0]))
    print({k: v for k, v in result.items() if k != "clips"})
    if not args.file:
        report = ROOT / f"{args.model}-{args.device}.json"
        report.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
