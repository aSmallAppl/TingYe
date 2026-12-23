"""Windowed entry point with a visible diagnostic for missing runtime files."""
import ctypes
import sys
from pathlib import Path

try:
    from desktop import main
    sys.exit(main())
except Exception as exc:
    root = Path(__file__).resolve().parents[1]
    ctypes.windll.user32.MessageBoxW(
        None, f"听页启动失败。请在项目目录打开 PowerShell，运行 .\\scripts\\setup.ps1。\n\n"
        f"{root}\n{type(exc).__name__}  {str(exc)[:400]}", "听页", 0x10)
