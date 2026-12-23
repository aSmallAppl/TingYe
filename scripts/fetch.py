"""Download test inputs and model files. Uses HTTPS_PROXY when configured."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shutil
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1] / ".runtime"
MODELS = {
    "base.en": (145216508, "2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef"),
    "small.en": (483545366, "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a"),
}
BLOCK = 2 * 1024**2
HASHES = {
    "base.en": "f3bc3821e9fc76a27bae538e11ae5b677dcdd352b4600429ce7951d398569aeb",
    "small.en": "666a9605530ac1f61fa8177f3702b4dacec9966749e42610839fcc32661d5fae",
    "tokenizer.json": "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df",
    "vocabulary.txt": "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf",
}


def digest(path, expected=""):
    with path.open("rb") as f:
        if expected.startswith("git:"):
            obj = hashlib.sha1(f"blob {path.stat().st_size}\0".encode(), usedforsecurity=False)
            return "git:" + hashlib.file_digest(f, lambda: obj).hexdigest()
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(url, dest, size, sha, workers):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size == size and digest(dest, sha) == sha:
        return
    chunks = dest.parent / (dest.name + ".chunks")
    chunks.mkdir(exist_ok=True)

    def fetch(i):
        start = i * BLOCK
        end = min(size, start + BLOCK) - 1
        path = chunks / f"part{i:03}"
        if path.exists() and path.stat().st_size == end - start + 1:
            return path
        for attempt in range(5):
            try:
                headers = {"Range": f"bytes={start}-{end}"} if size > BLOCK else {}
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=40) as res:
                    if headers and res.getheader("Content-Range") != f"bytes {start}-{end}/{size}":
                        raise ValueError("Invalid byte range")
                    data = res.read(end - start + 2)
                    if len(data) != end - start + 1:
                        raise ValueError("Incomplete data")
                    path.write_bytes(data)
                    return path
            except (OSError, ValueError):
                if attempt == 4:
                    raise
                time.sleep(1 + attempt)

    count = (size + BLOCK - 1) // BLOCK
    tmp = dest.with_suffix(".partial")
    with concurrent.futures.ThreadPoolExecutor(workers) as pool, tmp.open("wb") as f:
        for i, part in enumerate(pool.map(fetch, range(count)), 1):
            with part.open("rb") as src:
                shutil.copyfileobj(src, f)
            if i % 20 == 0:
                print(dest.name, i, "/", count, flush=True)
    if digest(tmp, sha) != sha:
        raise ValueError(f"Checksum mismatch for {dest}")
    tmp.replace(dest)
    for i in range(count):
        (chunks / f"part{i:03}").unlink()
    chunks.rmdir()
    print("Verified", dest, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("targets", nargs="*", default=[*MODELS, "jfk"])
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    if args.workers < 1 or not set(args.targets) <= {*MODELS, "jfk", "cublas", "piper"}:
        parser.error("Choose base.en, small.en, jfk, piper or cublas and a positive worker count")
    for name in args.targets:
        if name == "jfk":
            download("https://raw.githubusercontent.com/openai/whisper/main/tests/jfk.flac",
                     ROOT / "samples/jfk.flac", 1152693,
                     "63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715", 1)
        elif name == "piper":
            base = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/low/"
            folder = ROOT / "models" / "piper"
            for filename, size, sha in (
                ("MODEL_CARD", 345, "git:cd2267b26d4931212cb63e41e933ac5512e2c236"),
                ("en_US-lessac-low.onnx.json", 4882, "git:74579f6dc2d27a63130153a32e0c1224f5ccf24e"),
                ("en_US-lessac-low.onnx", 63201294, "f7d01dde371555732c4c314111ac79672b1a5ce2fc19266ab42178fd8df7f375"),
            ):
                download(base + filename + "?download=true", folder / filename, size, sha, args.workers)
        elif name == "cublas":
            meta = json.load(urllib.request.urlopen("https://pypi.org/pypi/nvidia-cublas-cu12/12.6.4.1/json", timeout=20))
            wheel = next(x for x in meta["urls"] if x["filename"].endswith("win_amd64.whl"))
            download(wheel["url"], ROOT / "wheels" / wheel["filename"], 434535301,
                     "9e4fa264f4d8a4eb0cdbd34beadc029f453b3bafae02401e999cf3d5a5af75f8", args.workers)
        else:
            size, sha = MODELS[name]
            folder = ROOT / "models" / name
            folder.mkdir(parents=True, exist_ok=True)
            base = f"https://huggingface.co/Systran/faster-whisper-{name}/resolve/main/"
            for filename in ("config.json", "tokenizer.json", "vocabulary.txt"):
                path = folder / filename
                expected = HASHES[name if filename == "config.json" else filename]
                if not path.exists() or digest(path) != expected:
                    with urllib.request.urlopen(base + filename, timeout=30) as resp:
                        data = resp.read()
                    if hashlib.sha256(data).hexdigest() != expected:
                        raise ValueError(f"SHA-256 mismatch for {path}")
                    path.write_bytes(data)
            download(base + "model.bin?download=true", folder / "model.bin", size, sha, args.workers)


if __name__ == "__main__":
    main()
