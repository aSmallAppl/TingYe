@echo off
setlocal
cd /d "%~dp0"
if /I "%~1"=="--legacy" goto legacy
if exist ".runtime\tingye-reader.exe" (
    if /I "%~1"=="--game" (
        start "" "%~dp0.runtime\tingye-reader.exe" --game
    ) else (
        start "" "%~dp0.runtime\tingye-reader.exe"
    )
    exit /b
)
:legacy
if exist "%USERPROFILE%\miniconda3\pythonw.exe" (
    start "" "%USERPROFILE%\miniconda3\pythonw.exe" -B "%~dp0scripts\launch.pyw"
) else (
    start "" pythonw.exe -B "%~dp0scripts\launch.pyw"
)
