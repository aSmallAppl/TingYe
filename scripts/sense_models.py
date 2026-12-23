"""Install optional WSD model weights from TMP, or fetch them with --download."""
import argparse
import hashlib
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
DEST = PROJECT / ".runtime/models/senses"
# File SHA-256 from the Hugging Face file pages. Refuse changed revisions.
MODELS = {
    "2b": ("unsloth/Qwen3.5-2B-GGUF", "Qwen3.5-2B-Q4_K_M.gguf",
           "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"),
    "reranker": ("ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF", "qwen3-reranker-0.6b-q8_0.gguf",
                 "22c9979ce4fbcdc5acdc310c6641c32797eff1aa980b8f7a2db8a8ea23429a48"),
    "4b": ("unsloth/Qwen3.5-4B-GGUF", "Qwen3.5-4B-Q4_K_M.gguf",
           "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4"),
}


def valid(path, expected):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == expected


def fetch(url, part):
    offset = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=25) as response:
        if response.status == 206:
            if not response.headers.get("Content-Range","").startswith(f"bytes {offset}-"):
                raise ValueError("服务器返回了不匹配的续传位置")
        elif response.status == 200:
            offset = 0
        else:
            raise ValueError("下载响应异常")
        first = response.read(65536)
        if not offset and not first.startswith(b"GGUF"):
            raise ValueError("没有收到 GGUF 模型文件")
        print(f"{part.name} 开始传输，已下载 {offset/1e6:.1f} MB", flush=True)
        with part.open("ab" if offset else "wb") as f:
            f.write(first)
            while data := response.read(1024*1024):
                f.write(data)


def install(key, download):
    repo, name, checksum = MODELS[key]
    path = DEST / name
    url = f"https://huggingface.co/{repo}/resolve/main/{name}?download=true"
    if path.exists():
        if not valid(path, checksum):
            raise ValueError("现有文件校验失败，未覆盖")
        print(name, "已安装")
        return True
    local = PROJECT / "TMP" / name
    part = path.with_suffix(".gguf.part")
    if local.is_file():
        if not valid(local, checksum):
            raise ValueError("TMP 中的文件校验失败，请确认下载完整")
        shutil.copyfile(local, part)
    elif part.exists() and valid(part, checksum):
        pass
    elif download:
        fetch(url, part)
    else:
        print(name, "待下载", url)
        return False
    if not valid(part, checksum):
        raise ValueError("SHA-256 校验失败，未安装")
    part.rename(path)
    print(name, "已校验并安装", flush=True)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download",action="store_true")
    parser.add_argument("--model",choices=MODELS)
    args = parser.parse_args()
    DEST.mkdir(parents=True,exist_ok=True)
    failed = False
    for key in ([args.model] if args.model else MODELS):
        try:
            if not install(key,args.download):
                failed = True
        except (OSError, ValueError) as exc:
            print(key, type(exc).__name__, str(getattr(exc,"reason",exc))[:160],flush=True)
            failed = True
    sys.exit(int(failed))
