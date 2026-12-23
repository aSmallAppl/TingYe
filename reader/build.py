"""Build the local Tauri application and place it next to the existing runtime."""
import argparse
from pathlib import Path
import os
import shutil
import subprocess

PROJECT = Path(__file__).resolve().parents[1]


def create_shortcuts():
    """Explorer should start the GUI directly, without a cmd.exe parent."""
    subprocess.run([
        "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", r"""
        $ErrorActionPreference = 'Stop'
        $root = (Get-Location).Path
        $exe = (Resolve-Path -LiteralPath '.runtime\tingye-reader.exe').Path
        $shell = New-Object -ComObject WScript.Shell
        foreach ($entry in @{'听页' = ''; '听页书架' = '--reader'}.GetEnumerator()) {
            $path = Join-Path $root ($entry.Key + '.lnk')
            $link = $shell.CreateShortcut($path)
            $link.TargetPath = $exe
            $link.Arguments = $entry.Value
            $link.WorkingDirectory = $root
            $link.Description = $entry.Key
            $link.Save()
        }
        """
    ], cwd=PROJECT, check=True)


def build(toolchain):
    env = os.environ.copy()
    if toolchain:
        base = toolchain.resolve(strict=True)
        bin_dir = base / "rust/lib/rustlib/x86_64-pc-windows-gnu/bin"
        paths = [base / "rust/bin", bin_dir, base / "tools/bin"]
        env["CARGO_HOME"] = str(base / "cargo")
        target = base / "target"
        env["RUSTFLAGS"] = (
            f"-C link-self-contained=yes -C linker={bin_dir / 'self-contained/x86_64-w64-mingw32-gcc.exe'} "
            f"-C dlltool={base / 'tools/bin/x86_64-w64-mingw32-dlltool.exe'}")
    else:
        paths = [Path.home() / ".cargo/bin"]
        target = PROJECT / ".runtime/reader-target"
    env["PATH"] = os.pathsep.join([*map(str, paths), env["PATH"]])
    env["CARGO_TARGET_DIR"] = str(target)
    cargo = shutil.which("cargo", path=env["PATH"])
    if not cargo:
        raise SystemExit("Rust and Cargo are required to build the desktop application.")
    subprocess.run([cargo, "build", "--locked", "--release", "--manifest-path",
                    "reader/src-tauri/Cargo.toml", "--features", "custom-protocol", "-j", "6"],
                   cwd=PROJECT, env=env, check=True)
    dest = PROJECT / ".runtime"
    dest.mkdir(exist_ok=True)
    for name in ("tingye-reader.exe", "WebView2Loader.dll"):
        src = target / "release" / name
        if name.endswith(".exe") or src.is_file():
            shutil.copy2(src, dest / name)
    create_shortcuts()
    print("Ready. Open 听页.lnk or 听页书架.lnk.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--toolchain", type=Path, help="Optional local GNU build environment")
    build(parser.parse_args().toolchain)
