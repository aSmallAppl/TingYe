@echo off
setlocal
cd /d "%~dp0"
if /I "%~1"=="--legacy" if exist ".runtime\tingye-reader-before-unified.exe" (
    start "" "%~dp0.runtime\tingye-reader-before-unified.exe"
    exit /b
)
if exist ".runtime\tingye-reader.exe" (
    start "" "%~dp0.runtime\tingye-reader.exe" --reader
    exit /b
)
if exist "%USERPROFILE%\miniconda3\python.exe" (
    "%USERPROFILE%\miniconda3\python.exe" -I -B -X utf8 scripts\reader_web.py
) else (
    python.exe -I -B -X utf8 scripts\reader_web.py
)
if errorlevel 1 pause
